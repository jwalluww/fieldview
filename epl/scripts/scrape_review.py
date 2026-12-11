"""
ReView (EPL): gameweek-by-gameweek "what happened" data + the season table and scoring leaders, from ESPN's public
site API; gameweeks come from FPL's fixture list (ESPN has no round field).

Writes into epl/data/review/:
  gw_<season>_<N>.json   one per gameweek with at least one final match (season = ESPN's season year, 2026 for
                         2026-27). A gameweek with matches still to play carries partial: true, games_remaining and
                         pending[] (no scores); postponed matches FPL still lists in the gameweek are in postponed[].
  index.json             {season, label, latest_gw, current_gw, next_gw, gws{N: {final, pending, postponed, first,
                         last}}, postponed[] (no gameweek), unjoined[], last_changed}
  season_<end year>.json the table (ESPN's, with form computed from the stored finals and ESPN's Champions League /
                         Europa League / Conference League / Relegation note), scorers and assisters top 10.
  fixtures.json          FPL's fixture map (kept when FPL's fetch fails).
Joining: each ESPN match is matched to an FPL fixture by the (home, away) pair, which is unique in a league season,
and must kick off within +/- 1 day of FPL's kickoff (a join that needed the tolerance is logged). FPL's `event` is
the gameweek; `event: null` = rearranged / postponed, listed in the index with no gameweek until FPL reschedules it.
An ESPN final with no FPL fixture, or an FPL-finished fixture with no ESPN final, goes to index.unjoined[].
Shared soccer parsing: shared/scripts/soccer_review.py. Any failure keeps the old files (exit 0).

Usage: python epl/scripts/scrape_review.py [--refetch-all]
"""
import argparse, glob, os, sys
from collections import Counter
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shared', 'scripts'))
import espn_review as espn
import soccer_review as soc
from espn_review import load_json, sides, utc_now, write_if_changed
from soccer_name_utils import ESPN_NAME_ALIASES, SOCCER_NAME_ALIASES, fold

OUT_DIR = os.path.join(ROOT, 'epl', 'data', 'review')
MASTER_PATH = os.path.join(ROOT, 'epl', 'data', 'epl_players_master.json')
BASE = 'https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/'
STANDINGS_URL = 'https://site.api.espn.com/apis/v2/sports/soccer/eng.1/standings?season={season}'
STATS_URL = BASE + 'statistics?season={season}'
FPL_BOOTSTRAP = 'https://fantasy.premierleague.com/api/bootstrap-static/'
FPL_FIXTURES = 'https://fantasy.premierleague.com/api/fixtures/'
TIMEOUT, RETRIES = 40, 2
TEAM_MAP = {'MAN': 'MUN', 'MNC': 'MCI'}  # ESPN abbreviation -> ours (= FPL's short name); the rest are identical
FIRST_MONTH = 8  # discovery starts on 1 August of the season's year
REFETCH_LATEST = 2
TOP_N = 10
BANDS = {'Champions League': 'ucl', 'Europa League': 'uel', 'Conference League': 'uecl', 'Relegation': 'rel'}
GROUP_OF = {'GKP': 'G', 'DEF': 'D', 'MID': 'M', 'FWD': 'F'}  # FPL position_group -> the slot group
# FPL's coarse group vs the slot ESPN lists him in: wing-backs sit in LM / RM slots and midfielders play up front,
# so neighbouring groups agree; only a goalkeeper must match a goalkeeper
COMPATIBLE = {'G': {'G'}, 'D': {'D', 'M'}, 'M': {'D', 'M', 'F'}, 'F': {'M', 'F'}}

unknown_codes = Counter()
TEAMS = set()  # our 20 codes, from the FPL fixture map


def get_json(path):
    url = path if path.startswith('https://') else BASE + path
    return espn.get_json(url, timeout=TIMEOUT, retries=RETRIES)


def code(abbr):
    return TEAM_MAP.get(abbr, abbr)


# ---------------------------------------------------------------- players

class Mapper:
    """ESPN athlete -> our player_id (epl_players_master.json, player_id = FPL id). Tiers, each needing exactly
    one candidate (and, when ESPN's slot is known, the same position group):
      name_team      the folded full name (or first + last name, or FPL's web name) within the team
      surname_team   the same last name within the team AND the same first initial (two teammates with one surname,
                     or a different first name, never match on the surname alone)
      overlap_team   word overlap within the team: same words in another order, one name's words inside the other's,
                     or the same first word plus another shared word
      alias          ESPN_NAME_ALIASES / SOCCER_NAME_ALIASES (FPL name -> other spelling), team first then league-wide
      name_league    the folded full name league-wide (a transfer: the club differs)
      overlap_league word overlap league-wide, at least two shared words including the last
    Anything else: None."""

    def __init__(self, path=MASTER_PATH):
        master = load_json(path) or {}
        self.players = list(master.values()) if isinstance(master, dict) else list(master)
        self.by_team_name, self.by_team_last, self.by_name, self.by_team_alias, self.by_alias = {}, {}, {}, {}, {}
        for p in self.players:
            team = p.get('team_short')
            full = p.get('name') or ''
            toks = fold_tokens(full)
            keys = {fold(full), fold(p.get('web_name')), fold(' '.join(toks[:1] + toks[-1:]))} - {''}
            for k in keys:
                self.by_team_name.setdefault((team, k), []).append(p)
            for k in {fold(full), fold(' '.join(toks[:1] + toks[-1:]))} - {''}:
                self.by_name.setdefault(k, []).append(p)
            for last in {toks[-1] if toks else '', fold(p.get('web_name'))} - {''}:
                self.by_team_last.setdefault((team, last), []).append(p)
            for alias in (ESPN_NAME_ALIASES.get(full), SOCCER_NAME_ALIASES.get(full)):
                if alias:
                    k = fold(alias)
                    self.by_team_alias.setdefault((team, k), []).append(p)
                    self.by_alias.setdefault(k, []).append(p)
        self.memo, self.claimed, self.by_espn = {}, {}, {}
        self.stats, self.unmatched = Counter(), Counter()
        self.ids = {}  # espn id -> (name, team, matched)

    @staticmethod
    def group(p):
        return GROUP_OF.get(p.get('position_group'))

    def _pick(self, cands, group):
        cands = list({p['player_id']: p for p in cands}.values())
        if group:
            cands = [p for p in cands if self.group(p) in COMPATIBLE[group]]
        return cands[0] if len(cands) == 1 else None

    def _overlap(self, name, cands, group, min_shared):
        toks = set(fold_tokens(name))
        last = fold_tokens(name)[-1:] or ['']
        hits = []
        for p in cands:
            ptoks = set(fold_tokens(p.get('name'))) | set(fold_tokens(p.get('web_name')))
            shared = toks & ptoks
            if len(shared) < min_shared or (last[0] not in ptoks and toks != ptoks):
                continue
            first = fold_tokens(name)[:1]
            same_set = toks == set(fold_tokens(p.get('name')))
            inside = toks <= ptoks or set(fold_tokens(p.get('name'))) <= toks
            same_first = bool(first) and first[0] in fold_tokens(p.get('name'))[:1] and len(shared) >= 2
            if same_set or inside or same_first:
                hits.append(p)
        return self._pick(hits, group)

    def _find(self, espn_id, name, team, group):
        toks = fold_tokens(name)
        keys = [k for k in dict.fromkeys([fold(name), fold(' '.join(toks[:1] + toks[-1:]))]) if k]
        for k in keys:
            p = self._pick(self.by_team_name.get((team, k), []), group)
            if p:
                return p, 'name_team'
        if toks:
            # same first initial: Andy / Andrew, Ben / Benjamin, Charalambos / Charalampos
            cands = [p for p in self.by_team_last.get((team, toks[-1]), [])
                     if len(toks) == 1 or fold_tokens(p.get('name'))[:1] == toks[:1]
                     or (fold_tokens(p.get('name')) and fold_tokens(p.get('name'))[0][:1] == toks[0][:1])
                     or fold(p.get('web_name')) == fold(name)]
            p = self._pick(cands, group)
            if p:
                return p, 'surname_team'
        team_players = [p for p in self.players if p.get('team_short') == team]
        p = self._overlap(name, team_players, group, 2 if len(toks) > 1 else 1)
        if p:
            return p, 'overlap_team'
        for k in keys:
            p = self._pick(self.by_team_alias.get((team, k), []), group) or self._pick(self.by_alias.get(k, []), group)
            if p:
                return p, 'alias'
        for k in keys:
            cands = [p for p in self.by_name.get(k, []) if self.claimed.get(p['player_id'], espn_id) == espn_id]
            p = self._pick(cands, group)
            if p:
                return p, 'name_league'
        if len(toks) > 1:
            p = self._overlap(name, [q for q in self.players if self.claimed.get(q['player_id'], espn_id) == espn_id], group, 2)
            if p:
                return p, 'overlap_league'
        return None, 'unmatched'

    def player_id(self, espn_id, name, team, pos=None, count=True):
        if not count and espn_id in self.by_espn:  # events: reuse the lineup's answer for this id
            return self.by_espn[espn_id]
        group = soc.SLOT_GROUP.get(pos or '')
        key = (espn_id, name, team)
        if key not in self.memo:
            p, how = self._find(espn_id, name, team, group)
            self.memo[key] = (p['player_id'] if p else None, how)
            if p and espn_id:
                self.claimed.setdefault(p['player_id'], espn_id)
        pid, how = self.memo[key]
        if count:
            if espn_id:
                self.by_espn[espn_id] = pid
                self.ids[espn_id] = (name, team, pid is not None)
            self.stats[how] += 1
            if pid is None:
                self.unmatched[(name, team)] += 1
        return pid


def fold_tokens(name):
    return [t for t in (fold(w) for w in (name or '').replace('-', ' ').split()) if t]


MAPPER = None


def mapper():
    global MAPPER
    if MAPPER is None:
        MAPPER = Mapper()
    return MAPPER


def person(a, team, pos=None, count=True):
    """{id, player_id, name} for an ESPN athlete object."""
    espn_id = str(a['id']) if a.get('id') else None
    name = a.get('displayName') or a.get('fullName') or a.get('shortName')
    if pos is None and isinstance(a.get('position'), dict):
        pos = a['position'].get('abbreviation')
    return {'id': espn_id, 'player_id': mapper().player_id(espn_id, name, team, pos, count), 'name': name}


class Soccer:
    """What soccer_review.parse_game needs from this league."""
    team = staticmethod(code)
    person = staticmethod(person)


SP = Soccer()


# ---------------------------------------------------------------- FPL fixtures (gameweeks)

def fetch_fixture_map(season):
    """-> {teams {id: code}, fixtures [{id, event, kickoff, home, away, finished}]} from FPL; raises when unusable."""
    teams = {t['id']: t['short_name'] for t in espn.get_json(FPL_BOOTSTRAP, timeout=TIMEOUT, retries=RETRIES)['teams']}
    fixtures = espn.get_json(FPL_FIXTURES, timeout=TIMEOUT, retries=RETRIES)
    rows = [{'id': f['id'], 'event': f.get('event'), 'kickoff': f.get('kickoff_time'),
             'home': teams[f['team_h']], 'away': teams[f['team_a']], 'finished': bool(f.get('finished'))}
            for f in fixtures]
    kicks = sorted(r['kickoff'] for r in rows if r['kickoff'])
    if len(teams) != 20 or len(rows) < 300 or not kicks:
        raise ValueError(f'FPL map looks wrong: {len(teams)} teams, {len(rows)} fixtures')
    if kicks[0][:4] != str(season) or kicks[-1][:4] not in (str(season), str(season + 1)):
        raise ValueError(f'FPL fixtures run {kicks[0][:10]}..{kicks[-1][:10]}, not the {season} season')
    return {'season': season, 'teams': {str(k): v for k, v in sorted(teams.items())}, 'fixtures': rows}


def load_fixture_map(season):
    """FPL's fixture map; the stored one when the fetch fails. None when there is neither."""
    path = os.path.join(OUT_DIR, 'fixtures.json')
    old = load_json(path)
    try:
        new = fetch_fixture_map(season)
        if write_if_changed(path, new, old, one_line_rows=True):
            print(f'fixtures: wrote {len(new["fixtures"])} FPL fixtures')
        else:
            print(f'fixtures: {len(new["fixtures"])} FPL fixtures, unchanged')
        return new
    except Exception as ex:
        print(f'GUARD: FPL fixtures: {type(ex).__name__}: {ex}; keeping the stored fixture map')
    return old if old and old.get('season') == season else None


def day_gap(a, b):
    """Days between two ISO timestamps' UTC dates."""
    da, db = datetime.fromisoformat(a.replace('Z', '+00:00')).date(), datetime.fromisoformat(b.replace('Z', '+00:00')).date()
    return abs((da - db).days)


def join_events(events, fixtures):
    """{espn id: FPL fixture or None}, unjoined[] (ESPN side), and the joins that needed the tolerance."""
    by_pair = {}
    for f in fixtures:
        by_pair.setdefault((f['home'], f['away']), []).append(f)
    joined, unjoined, tolerance = {}, [], []
    for ev in events.values():
        comp = ev['competitions'][0]
        t = sides(comp)
        h, a = code(t['home']['team']['abbreviation']), code(t['away']['team']['abbreviation'])
        cands = by_pair.get((h, a), [])
        near = [(day_gap(ev['date'], f['kickoff']) if f['kickoff'] else 99, f) for f in cands]
        near = [x for x in near if x[0] <= 1]
        if near:
            gap, f = min(near, key=lambda x: x[0])
            if gap:
                tolerance.append(f'{h}-{a} ESPN {ev["date"][:10]} vs FPL {f["kickoff"][:10]}')
            joined[ev['id']] = f
            continue
        unscheduled = [f for f in cands if f['event'] is None]
        if len(unscheduled) == 1:  # FPL has not rescheduled it yet: no gameweek
            joined[ev['id']] = unscheduled[0]
            continue
        joined[ev['id']] = None
        unjoined.append({'source': 'espn', 'id': ev['id'], 'kickoff': ev['date'], 'home': h, 'away': a,
                         'reason': 'no FPL fixture for this pair within a day of ESPN\'s kickoff'})
    return joined, unjoined, tolerance


# ---------------------------------------------------------------- discovery

def shown(ev):
    comp = ev['competitions'][0]
    codes = [code(c['team'].get('abbreviation')) for c in comp['competitors']]
    bad = [c for c in codes if c not in TEAMS]
    if bad:
        unknown_codes.update(bad)
        return False
    return True


def next_month(first):
    return (first + timedelta(days=32)).replace(day=1)


def fetch_month(month, season, events):
    try:
        found = get_json(f'scoreboard?dates={month}&limit=1000').get('events') or []
    except Exception as ex:
        print(f'GUARD: month {month}: {type(ex).__name__}: {ex}')
        return False
    kept = 0
    for ev in found:
        try:
            if (ev.get('season') or {}).get('year') == season and shown(ev):
                events[ev['id']] = ev
                kept += 1
        except (KeyError, IndexError, TypeError) as ex:
            print(f'  WARN: unreadable event {ev.get("id")}: {type(ex).__name__}: {ex}')
    print(f'month {month}: {len(found)} matches listed, {kept} shown')
    return True


def stored_gws(season):
    out = {}
    for path in glob.glob(os.path.join(OUT_DIR, f'gw_{season}_*.json')):
        d = load_json(path)
        if d and d.get('season') == season and d.get('gw'):
            out[d['gw']] = d
    return out


def unplayed(ev, f, state=None):
    comp = ev['competitions'][0]
    t = sides(comp)
    out = {'id': ev['id'], 'kickoff': ev['date']}
    if state:
        out['state'] = comp['status']['type'].get('state')
    out['home'] = {'team': code(t['home']['team']['abbreviation'])}
    out['away'] = {'team': code(t['away']['team']['abbreviation'])}
    return out


def fpl_unplayed(f):
    return {'id': f'fpl{f["id"]}', 'kickoff': f['kickoff'], 'state': 'pre', 'home': {'team': f['home']}, 'away': {'team': f['away']}}


# ---------------------------------------------------------------- gameweeks

def build_gw(season, gw, finals, pending, postponed, old):
    """The gameweek file's content. Raises on a failed summary or parse."""
    stored = {g['id']: g for g in (old or {}).get('games') or []}
    labels, games = soc.BOX_LABELS, []
    for ev in sorted(finals, key=lambda e: (e['date'], e['id'])):
        _, game = soc.parse_game(SP, ev, get_json(f'summary?event={ev["id"]}'))
        game['gw'] = gw
        prev = stored.get(ev['id'])
        if prev:
            game['highlights'] = espn.merge_highlights(prev.get('highlights') or [], game['highlights'])
        if not any(game['box'].values()):
            if not (prev and any((prev.get('box') or {}).values())):
                raise ValueError(f'match {ev["id"]} is final but has no box score')
            print(f'  match {ev["id"]}: no box score this time; keeping the stored one')
            game['box'] = prev['box']
        games.append(game)
    out = {'season': season, 'gw': gw, 'box_labels': labels, 'games': games}
    if pending:
        out.update(partial=True, games_remaining=len(pending), pending=pending)
    if postponed:
        out['postponed'] = postponed
    return out


def update_gws(season, fx, refetch_all=False):
    fixtures = fx['fixtures']
    stored = stored_gws(season)
    complete = sorted(n for n, v in stored.items() if not v.get('partial'))
    redo = set(complete[-REFETCH_LATEST:]) | {n for n, v in stored.items() if v.get('partial')}
    today = espn.today_us()
    everything = refetch_all or not stored
    start = datetime(season, FIRST_MONTH, 1).date() if everything else (today.replace(day=1) - timedelta(days=1))
    months, m = set(), start.replace(day=1)
    while m <= today:
        months.add(m.strftime('%Y%m'))
        m = next_month(m)
    # FPL moved a stored match to another gameweek (a rearranged fixture): both gameweeks are rebuilt, and the match's
    # month is looked at even when it is long past
    fx_pair = {(f['home'], f['away']): f for f in fixtures}
    for n, d in stored.items():
        for g in d['games']:
            f = fx_pair.get((g['home']['team'], g['away']['team']))
            if f and f['event'] is not None and f['event'] != n:
                print(f'gw {n}: FPL now lists {g["home"]["team"]} v {g["away"]["team"]} in gameweek {f["event"]}; rebuilding both')
                redo |= {n, f['event']}
                months |= {g['kickoff'][:4] + g['kickoff'][5:7]} | ({f['kickoff'][:4] + f['kickoff'][5:7]} if f['kickoff'] else set())
    # a redo gameweek's matches may kick off in a month we would not otherwise look at
    months |= {f['kickoff'][:4] + f['kickoff'][5:7] for f in fixtures if f['event'] in redo and f['kickoff']}
    events = {}
    fetched = {mo: fetch_month(mo, season, events) for mo in sorted(months)}
    joined, unjoined, tolerance = join_events(events, fixtures)
    for t in tolerance:
        print(f'join needed the +/-1 day tolerance: {t}')

    by_gw = {}
    index_ppd = []
    for ev in events.values():
        f = joined.get(ev['id'])
        if f is None:
            continue
        state = soc.state_of(ev)
        if f['event'] is None:
            if state in ('postponed', 'abandoned'):
                index_ppd.append({**unplayed(ev, f), 'status': 'Postponed' if state == 'postponed' else 'Abandoned'})
            elif state == 'final':
                unjoined.append({'source': 'espn', 'id': ev['id'], 'kickoff': ev['date'], 'home': f['home'], 'away': f['away'],
                                 'reason': 'final, but FPL lists it with no gameweek'})
            continue
        by_gw.setdefault(f['event'], {'final': [], 'pending': [], 'postponed': []})
        key = {'final': 'final', 'pending': 'pending'}.get(state, 'postponed')
        by_gw[f['event']][key].append((ev, f, state))
    # a stored match FPL no longer gives a gameweek (or the pair no longer joins) stays where it was stored, and is
    # still reported in unjoined[]: a played match must not vanish from a gameweek because a fixture list hiccuped
    for n, d in stored.items():
        for g in d['games']:
            ev = events.get(g['id'])
            if ev is not None and soc.state_of(ev) == 'final' and (joined.get(g['id']) is None or joined[g['id']]['event'] is None):
                by_gw.setdefault(n, {'final': [], 'pending': [], 'postponed': []})
                if g['id'] not in {e['id'] for e, _, _ in by_gw[n]['final']}:
                    by_gw[n]['final'].append((ev, None, 'final'))
    fx_seen = {f['id'] for ev_id, f in joined.items() if f}
    for f in fixtures:
        if f['id'] in fx_seen or f['event'] is None:
            continue
        in_months = f['kickoff'] and (f['kickoff'][:4] + f['kickoff'][5:7]) in fetched and fetched[f['kickoff'][:4] + f['kickoff'][5:7]]
        if f['finished'] and in_months:
            unjoined.append({'source': 'fpl', 'id': str(f['id']), 'kickoff': f['kickoff'], 'home': f['home'], 'away': f['away'],
                             'reason': 'FPL has it finished but ESPN lists no match for this pair'})
        elif not f['finished'] and f['event'] in redo | set(by_gw):
            by_gw.setdefault(f['event'], {'final': [], 'pending': [], 'postponed': []})
            by_gw[f['event']].setdefault('fpl_only', []).append(f)

    changed = False
    for gw in sorted(by_gw):
        old = stored.get(gw)
        grp = by_gw[gw]
        final_ids = {e['id'] for e, _, _ in grp['final']}
        stored_ids = {g['id'] for g in (old or {}).get('games') or []}
        # a stored game that FPL moved to another gameweek is no longer this gameweek's
        moved_out = {i for i in stored_ids if i in joined and (joined[i] is None or joined[i]['event'] != gw)}
        membership_changed = bool(old) and (final_ids - stored_ids or moved_out)
        if old and gw not in redo and not refetch_all and not membership_changed:
            continue
        if not final_ids:
            continue
        kept_stored = stored_ids - moved_out
        if old and len(final_ids) < len(kept_stored):
            print(f'gw {gw}: GUARD: {len(final_ids)} final matches but {len(kept_stored)} stored; keeping the old file')
            continue
        pend = [unplayed(e, f, state=True) for e, f, _ in grp['pending']] + [fpl_unplayed(f) for f in grp.get('fpl_only', [])]
        ppd = [{**unplayed(e, f), 'status': 'Postponed' if s == 'postponed' else 'Abandoned'} for e, f, s in grp['postponed']]
        try:
            data = build_gw(season, gw, [e for e, _, _ in grp['final']], pend, ppd, old)
            path = os.path.join(OUT_DIR, f'gw_{season}_{gw}.json')
            if not write_if_changed(path, data, old, one_line_rows=True):
                print(f'gw {gw}: unchanged')
                continue
        except Exception as ex:
            print(f'gw {gw}: GUARD: {type(ex).__name__}: {ex}; nothing written for this gameweek')
            continue
        stored[gw] = data
        changed = True
        rows = sum(len(r) for g in data['games'] for r in g['box'].values())
        print(f'gw {gw}: wrote {len(data["games"])} final'
              + (f', {data["games_remaining"]} remaining' if data.get('partial') else '')
              + (f', {len(data["postponed"])} postponed' if data.get('postponed') else '')
              + f', {rows} box rows, highlights {sum(len(g["highlights"]) for g in data["games"])}')

    if not stored:
        print('GUARD: no gameweek with a final match; no gameweek files written')
        return stored
    write_index(season, stored, fixtures, index_ppd, unjoined, changed)
    return stored


def write_index(season, gws, fixtures, index_ppd, unjoined, changed):
    old = load_json(os.path.join(OUT_DIR, 'index.json')) or {}
    old = old if old.get('season') == season else {}
    nums = sorted(gws)
    with_final = [n for n in nums if gws[n]['games']]
    done = [n for n in with_final if not gws[n].get('partial')]
    current = with_final[-1] if with_final else None
    later = sorted({f['event'] for f in fixtures if f['event'] and (current is None or f['event'] > current)})
    new = {'season': season, 'label': f'{season}-{(season + 1) % 100:02d}', 'latest_gw': done[-1] if done else None,
           'current_gw': current, 'next_gw': later[0] if later else None,
           'gws': {str(n): {'final': len(gws[n]['games']), 'pending': len(gws[n].get('pending') or []),
                            'postponed': len(gws[n].get('postponed') or []),
                            'first': min(g['kickoff'] for g in gws[n]['games']),
                            'last': max(g['kickoff'] for g in gws[n]['games'])} for n in nums},
           'postponed': sorted(index_ppd, key=lambda x: x['kickoff']),
           'unjoined': sorted(unjoined, key=lambda x: (x['kickoff'] or '', x['id']))}
    new['last_changed'] = (utc_now('%Y-%m-%d') if changed or not old.get('last_changed') else old['last_changed'])
    if new != old:
        espn.write_json(os.path.join(OUT_DIR, 'index.json'), new, one_line_rows=True)
    print(f'index: season {season}, {len(nums)} gameweeks {nums[0]}..{nums[-1]}, '
          f'{sum(v["final"] for v in new["gws"].values())} finals, latest complete {new["latest_gw"]}, '
          f'current {new["current_gw"]}, {len(new["postponed"])} postponed with no gameweek, '
          f'{len(new["unjoined"])} unjoined, last_changed {new["last_changed"]}')
    for u in new['unjoined']:
        print(f'  UNJOINED ({u["source"]}) {u["home"]}-{u["away"]} {u["kickoff"]}: {u["reason"]}')


# ---------------------------------------------------------------- season

def stat(entry, name):
    for s in entry.get('stats') or []:
        if s.get('name') == name:
            return s
    return {}


def parse_standings(data, season, forms):
    kids = data.get('children') or []
    if len(kids) != 1:
        raise ValueError(f'expected one table, got {len(kids)}')
    table = kids[0]['standings']
    if table.get('season') != season:
        raise ValueError(f'standings are for season {table.get("season")}')
    rows = []
    for e in table['entries']:
        def n(name):
            return int(round(float(stat(e, name)['value'])))
        note = (e.get('note') or {}).get('description')
        t = code(e['team']['abbreviation'])
        ded = (stat(e, 'deductions').get('displayValue') or '').strip()
        rows.append({'rank': n('rank'), 'team': t, 'name': e['team'].get('displayName'), 'played': n('gamesPlayed'),
                     'wins': n('wins'), 'draws': n('ties'), 'losses': n('losses'), 'gf': n('pointsFor'),
                     'ga': n('pointsAgainst'), 'gd': n('pointsFor') - n('pointsAgainst'), 'points': n('points'),
                     'deducted': int(float(ded)) if ded.replace('.', '', 1).isdigit() else 0,
                     'form': forms.get(t, ''), 'note': note, 'band': BANDS.get(note)})
    teams = {r['team'] for r in rows}
    if len(rows) != 20 or teams != TEAMS:
        raise ValueError(f'expected the 20 known teams, got {len(rows)} (unknown: {sorted(teams - TEAMS)})')
    if any(r['wins'] + r['draws'] + r['losses'] != r['played'] for r in rows):
        raise ValueError('W + D + L is not games played')
    if any(r['points'] != 3 * r['wins'] + r['draws'] - r['deducted'] for r in rows):
        raise ValueError('points are not 3W + D')
    if sum(r['wins'] for r in rows) != sum(r['losses'] for r in rows) or sum(r['gf'] for r in rows) != sum(r['ga'] for r in rows):
        raise ValueError('wins do not balance losses, or goals for do not balance goals against')
    if not any(r['played'] for r in rows):
        raise ValueError('no matches played yet')
    if sorted(r['rank'] for r in rows) != list(range(1, 21)):
        raise ValueError('ranks are not 1..20')
    rows.sort(key=lambda r: r['rank'])
    return rows


def parse_scoring_leaders(data, season):
    if (data.get('season') or {}).get('year') != season:
        raise ValueError('statistics are not for this season')
    cats = {c['name']: c for c in data.get('stats') or []}
    out = {}
    for key, label in (('goalsLeaders', 'Goals'), ('assistsLeaders', 'Assists')):
        rows = []
        for e in (cats.get(key) or {}).get('leaders') or []:
            a = e['athlete']
            value = int(float(e['value']))
            rank = rows[-1]['rank'] if rows and rows[-1]['value'] == value else len(rows) + 1
            if rank > TOP_N:
                break
            team = code((a.get('team') or {}).get('abbreviation'))
            p = person(a, team, None, count=False)
            rows.append({'rank': rank, 'id': p['id'], 'player_id': p['player_id'], 'name': p['name'], 'team': team,
                         'value': value})
        if not rows:
            raise ValueError(f'no {label} leaders')
        out['goals' if key == 'goalsLeaders' else 'assists'] = {'label': label, 'rows': rows}
    return out


def form_by_team(gws):
    """Last five results per team (oldest first), from the stored finals."""
    games = sorted((g for d in gws.values() for g in d['games']), key=lambda g: (g['kickoff'], g['id']))
    seq = {}
    for g in games:
        for side, other in (('home', 'away'), ('away', 'home')):
            a, b = g[side]['score'], g[other]['score']
            seq.setdefault(g[side]['team'], []).append('W' if a > b else 'L' if a < b else 'D')
    return {t: ''.join(r[-5:]) for t, r in seq.items()}


def update_season(season, gws):
    path = os.path.join(OUT_DIR, f'season_{season + 1}.json')
    old = load_json(path) or {}
    new = espn.without_stamp(old)
    new.update(season=season, label=f'{season}-{(season + 1) % 100:02d}')
    today = utc_now('%Y-%m-%d')
    try:
        rows = parse_standings(get_json(STANDINGS_URL.format(season=season)), season, form_by_team(gws))
        if rows != old.get('standings'):
            new.update(standings=rows, standings_updated=today)
        print(f'standings: {len(rows)} teams')
    except Exception as ex:
        print(f'GUARD: standings: {type(ex).__name__}: {ex}; keeping the old standings')
    try:
        found = parse_scoring_leaders(get_json(STATS_URL.format(season=season)), season)
        if found != old.get('leaders'):
            new.update(leaders=found, leaders_updated=today)
        print(f'leaders: goals {len(found["goals"]["rows"])} rows, assists {len(found["assists"]["rows"])} rows')
    except Exception as ex:
        print(f'GUARD: leaders: {type(ex).__name__}: {ex}; keeping the old leaders')
    if not (new.get('standings') or new.get('leaders')):
        return
    if not write_if_changed(path, new, old, one_line_rows=True):
        print('season file: unchanged')
        return
    print(f'season file: wrote {os.path.basename(path)}')


def report_mapping():
    m = mapper()
    total = sum(m.stats.values())
    if not total:
        return
    hit = total - m.stats['unmatched']
    print(f'players: {hit}/{total} lineup rows mapped to player_id ({100 * hit / total:.1f}%), tiers {dict(m.stats)}')
    ids_hit = sum(1 for v in m.ids.values() if v[2])
    print(f'  unique ESPN players: {ids_hit}/{len(m.ids)} mapped ({100 * ids_hit / len(m.ids):.1f}%)')
    if m.unmatched:
        print(f'  unmatched ({len(m.unmatched)} players):')
        for (n, t), k in sorted(m.unmatched.items()):
            print(f'    {n} ({t}) x{k}')
    if unknown_codes:
        print(f'  WARN: dropped matches with unknown ESPN team codes: {dict(unknown_codes)}')


def main():
    ap = argparse.ArgumentParser(description='Refresh EPL ReView data.')
    ap.add_argument('--refetch-all', action='store_true', help='re-fetch every gameweek of the season')
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    try:
        season = int(get_json('scoreboard')['season']['year'])
    except Exception as ex:
        print(f'GUARD: {type(ex).__name__}: {ex}; keeping existing review files')
        return
    fx = load_fixture_map(season)
    if not fx:
        print('GUARD: no FPL fixture map (fetch failed, none stored); keeping existing review files')
        return
    TEAMS.clear()
    TEAMS.update(fx['teams'].values())
    gws = {}
    try:
        gws = update_gws(season, fx, args.refetch_all)
    except Exception as ex:
        print(f'GUARD: gameweeks: {type(ex).__name__}: {ex}; keeping existing files')
    try:
        update_season(season, stored_gws(season))
    except Exception as ex:
        print(f'GUARD: season: {type(ex).__name__}: {ex}; keeping existing files')
    report_mapping()


if __name__ == '__main__':
    main()
    sys.exit(0)
