"""
ReView (MLS): day-by-day "what happened" data + standings, playoffs and scoring leaders, from ESPN's public site API.

Writes into mls/data/review/:
  day_<YYYY-MM-DD>.json  one per US Eastern day with at least one final match (the shared day pipeline in
                         shared/scripts/espn_review.py: partial days carry partial / games_remaining / pending[],
                         postponed matches are in postponed[]). Matches: shared/scripts/soccer_review.py plus
                         stage, conf, note, decided (reg | aet | pens) and, after a shootout, shootout {home, away, kicks[]}.
  index.json             {season, label, latest_day, current_day, next_day, days{date: {final, pending, postponed}}, last_changed}
  season_<year>.json     (an MLS season is one calendar year) standings (two conferences of 15), the playoffs by round with
                         the Round One best-of-3 series built from the stored matches, scorers and assisters top 10.

Stages come from ESPN's season-type slug: regular-season, <east|west>-conference-playoffs---wild-card | round-one |
semifinals | final, mls-cup. Anything else (the All-Star game, another competition, an unknown slug) is dropped and logged.
Player ids: ESPN's athlete id IS our mls_players_master.json player_id; an id not in the master is left unlinked (never
name-matched) and listed at the end. Off-season: nothing is written and nothing changes, so the job does not commit;
a new season (2027's sprint season) gets its own season file and the index switches to it once it has a final.
Any failure keeps the old files (exit 0).

Usage: python mls/scripts/scrape_review.py [--refetch-all]
"""
import argparse, glob, os, re, sys
from collections import Counter
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shared', 'scripts'))
import espn_review as espn
import soccer_review as soc
from espn_review import load_json, sides, utc_now, write_if_changed, write_json
from soccer_name_utils import fold

OUT_DIR = os.path.join(ROOT, 'mls', 'data', 'review')
MASTER_PATH = os.path.join(ROOT, 'mls', 'data', 'mls_players_master.json')
BASE = 'https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/'
STANDINGS_URL = 'https://site.api.espn.com/apis/v2/sports/soccer/usa.1/standings?season={season}'
STATS_URL = BASE + 'statistics?season={season}'
LEAGUE_MARK = '~l:770~'  # ESPN's league id for MLS inside an event uid
TIMEOUT, RETRIES = 40, 2
TOP_N = 10
STAGE_ORDER = ['regular', 'wild_card', 'round_one', 'conf_semis', 'conf_final', 'mls_cup']
PLAYOFF_STAGES = STAGE_ORDER[1:]
STAGE_LABEL = {'regular': 'Regular season', 'wild_card': 'Wild Card', 'round_one': 'Round One (best-of-3)',
               'conf_semis': 'Conference Semifinals', 'conf_final': 'Conference Finals', 'mls_cup': 'MLS Cup'}
TAIL_STAGE = {'wild-card': 'wild_card', 'round-one': 'round_one', 'semifinals': 'conf_semis', 'final': 'conf_final'}
CONF_OF = {'eastern': 'East', 'western': 'West', 'Eastern Conference': 'East', 'Western Conference': 'West'}
DECIDED = {'STATUS_FULL_TIME': 'reg', 'STATUS_FINAL_AET': 'aet', 'STATUS_FINAL_PEN': 'pens'}

TEAMS = set()          # our 30 codes, from the master
MASTER_IDS = {}        # player_id -> master row
unknown_codes = Counter()   # dropped: a side outside our 30 clubs (All-Star sides, TBD placeholders)
dropped = Counter()         # dropped for another reason: (reason, detail)
seen_stages = Counter()     # stage of every shown event
seen_pending = {}           # shown, unplayed playoff events by id (the season file lists upcoming rounds)


def get_json(path):
    url = path if path.startswith('https://') else BASE + path
    return espn.get_json(url, timeout=TIMEOUT, retries=RETRIES)


def stage_of(ev):
    """(stage, conference) from ESPN's season-type slug, or None for anything that is not an MLS league match."""
    slug = (ev.get('season') or {}).get('slug') or ''
    if slug in ('regular-season', 'sprint-season'):
        return 'regular', None
    if slug == 'mls-cup':
        return 'mls_cup', None
    m = re.match(r'^(eastern|western)-conference-playoffs---(.+)$', slug)
    if m and m.group(2) in TAIL_STAGE:
        return TAIL_STAGE[m.group(2)], CONF_OF[m.group(1)]
    return None


def note_of(comp):
    notes = comp.get('notes') or []
    return (notes[0].get('headline') or notes[0].get('text')) if notes else None


# ---------------------------------------------------------------- players

class Ids:
    """ESPN athlete id -> our player_id: the same number when the master has him, else None (never name-matched)."""

    def __init__(self):
        self.rows = Counter()      # lineup rows: 'linked' / 'unlinked'
        self.ids = {}              # espn id -> (name, team, linked)
        self.unlinked = Counter()  # (name, team) -> rows
        self.suspect = {}          # espn id -> (espn name, master name): the id is linked but the names share no word

    def check(self, espn_id, name):
        p = MASTER_IDS.get(espn_id)
        if p is None:
            return None
        a = {fold(t) for t in re.split(r'[\s-]+', name or '') if t}
        b = {fold(t) for t in re.split(r'[\s-]+', p.get('name') or '') if t}
        if a and b and not (a & b):
            self.suspect[espn_id] = (name, p.get('name'))
        return espn_id

    def player_id(self, espn_id, name, team, count):
        pid = self.check(espn_id, name) if espn_id else None
        if count:
            if espn_id:
                self.ids[espn_id] = (name, team, pid is not None)
            self.rows['linked' if pid else 'unlinked'] += 1
            if pid is None:
                self.unlinked[(name, team)] += 1
        return pid


IDS = Ids()


def person(a, team, pos=None, count=True):
    espn_id = str(a['id']) if a.get('id') else None
    name = a.get('displayName') or a.get('fullName') or a.get('shortName')
    return {'id': espn_id, 'player_id': IDS.player_id(espn_id, name, team, count), 'name': name}


class Soccer:
    """What soccer_review.parse_game needs from this league."""
    team = staticmethod(lambda abbr: abbr)
    person = staticmethod(person)


SP = Soccer()


# ---------------------------------------------------------------- the day sport

def shootout_block(ev, summary, side_team):
    """{home, away, kicks[]} for a match decided on penalties. Shootout kicks are NOT match events or goals: ESPN keeps
    them in summary.shootout, apart from keyEvents."""
    comp = ev['competitions'][0]
    t = sides(comp)
    scored = {s: t[s].get('shootoutScore') for s in ('home', 'away')}
    kicks = []
    side_of_id = {str(t[s]['team']['id']): s for s in ('home', 'away')}
    for block in summary.get('shootout') or []:
        side = side_of_id.get(str(block.get('id')))
        if side is None:
            raise ValueError(f'match {ev["id"]}: shootout block for an unknown team {block.get("id")}')
        for shot in block.get('shots') or []:
            p = person({'id': shot.get('playerId'), 'displayName': shot.get('player')}, side_team[side], None, count=False)
            kicks.append({'team': side_team[side], 'n': shot.get('shotNumber'), 'id': p['id'], 'player_id': p['player_id'],
                          'name': p['name'], 'scored': bool(shot.get('didScore')), '_k': int(shot.get('id') or 0)})
    kicks.sort(key=lambda k: k['_k'])
    for k in kicks:
        del k['_k']
    made = {s: sum(1 for k in kicks if k['team'] == side_team[s] and k['scored']) for s in ('home', 'away')}
    if kicks and any(scored[s] is not None and int(float(scored[s])) != made[s] for s in made):
        print(f'  WARN: match {ev["id"]}: shootout kicks {made} vs ESPN shootoutScore {scored}')
    if not kicks and None in scored.values():
        raise ValueError(f'match {ev["id"]}: decided on penalties but no shootout data')
    if not kicks:
        made = {s: int(float(scored[s])) for s in scored}
    return {'home': made['home'], 'away': made['away'], 'kicks': kicks}


class MLS(espn.DaySport):
    out_dir = OUT_DIR
    first_month = 2        # the season starts in February (2027's sprint season on 2027-02-20)
    time_key = 'kickoff'
    empty_labels = soc.BOX_LABELS
    max_age_days = 10      # a finished day is only re-fetched for ten days (ESPN's stat corrections); partial days always

    def get_json(self, path):
        return get_json(path)

    def first_date(self, season):
        return date(season, 2, 1)

    def season_label(self, season):
        return str(season)

    def shown(self, ev):
        if LEAGUE_MARK not in (ev.get('uid') or ''):
            dropped[('another competition', (ev.get('uid') or '?')[:40])] += 1
            return False
        comp = ev['competitions'][0]
        codes = [c['team'].get('abbreviation') for c in comp['competitors']]
        bad = [c for c in codes if c not in TEAMS]
        if bad:
            unknown_codes.update(bad)
            return False
        st = stage_of(ev)
        if st is None:
            dropped[('unknown season type', (ev.get('season') or {}).get('slug'))] += 1
            return False
        seen_stages[st[0]] += 1
        if espn.state_of(ev) == 'pending' and st[0] != 'regular':
            seen_pending[ev['id']] = ev
        return True

    def unplayed_fields(self, ev):
        stage, conf = stage_of(ev)
        out = {'stage': stage, 'conf': conf}
        note = note_of(ev['competitions'][0])
        if note:
            out['note'] = note
        return out

    def team(self, competitor):
        return competitor['team']['abbreviation']

    def parse_game(self, ev, summary):
        labels, g = soc.parse_game(SP, ev, summary)
        comp = ev['competitions'][0]
        stage, conf = stage_of(ev)
        status = comp['status']['type']['name']
        g['stage'], g['conf'] = stage, conf
        g['note'] = note_of(comp)
        g['decided'] = DECIDED.get(status, 'reg')
        if g['decided'] == 'pens':
            g['shootout'] = shootout_block(ev, summary, {'home': g['home']['team'], 'away': g['away']['team']})
            hs, as_ = g['shootout']['home'], g['shootout']['away']
            g['home']['winner'], g['away']['winner'] = hs > as_, as_ > hs
        elif g['decided'] == 'reg' and status not in DECIDED:
            print(f'  WARN: match {ev["id"]}: unexpected final status {status}')
        return labels, g

    def check_game(self, game, labels):
        a, b = game['home']['score'], game['away']['score']
        if game['decided'] != 'pens' and (a != b) != any(game[s]['winner'] for s in ('home', 'away')):
            print(f'  WARN: match {game["id"]}: winner flags disagree with the score {a}-{b}')
        if game['decided'] == 'pens' and a != b:
            print(f'  WARN: match {game["id"]}: decided on penalties but the score is {a}-{b}')


SPORT = MLS()


# ---------------------------------------------------------------- series (Round One, best-of-3)

def match_winner(g):
    """'home' / 'away' / None (a draw in a match that is not decided on penalties)."""
    if g['home']['score'] != g['away']['score']:
        return 'home' if g['home']['score'] > g['away']['score'] else 'away'
    if g.get('shootout'):
        return 'home' if g['shootout']['home'] > g['shootout']['away'] else 'away'
    return None


def build_series(finals):
    """Round One series from the stored matches: [{conf, teams[2], games[ids], wins{team: n}, winner, state[per game]}].
    state[i] is the tally after game i (what ESPN's note on that game should say)."""
    groups = {}
    for g in finals:
        if g.get('stage') != 'round_one':
            continue
        groups.setdefault((g.get('conf'), frozenset((g['home']['team'], g['away']['team']))), []).append(g)
    out = []
    for (conf, teams), games in groups.items():
        games.sort(key=lambda g: (g['kickoff'], g['id']))
        wins = {t: 0 for t in teams}
        after, winner = [], None
        for g in games:
            w = match_winner(g)
            if w:
                wins[g[w]['team']] += 1
            after.append(dict(wins))
            if winner is None and any(v >= 2 for v in wins.values()):
                winner = max(wins, key=wins.get)
        out.append({'conf': conf, 'teams': sorted(teams), 'games': [g['id'] for g in games], 'wins': dict(wins),
                    'winner': winner, 'after': after})
    return out


NOTE_RE = re.compile(r'^(?P<t>[A-Z]+) (?:leads|win|wins) series (?P<a>\d)-(?P<b>\d)$')


def check_series(series, finals):
    """Compare the built series with ESPN's note on each Round One match; prints a WARN per disagreement."""
    by_id = {g['id']: g for g in finals}
    bad = checked = 0
    for s in series:
        for i, gid in enumerate(s['games']):
            note = (by_id[gid].get('note') or '').strip()
            tally = sorted(s['after'][i].values(), reverse=True)
            m = NOTE_RE.match(note)
            if m:
                ok = sorted([int(m['a']), int(m['b'])], reverse=True) == tally and m['t'] in s['teams'] \
                    and s['after'][i][m['t']] == max(tally)
            elif note.startswith('Series tied'):
                ok = tally[0] == tally[1] and note == f'Series tied {tally[0]}-{tally[1]}'
            else:
                continue
            checked += 1
            if not ok:
                bad += 1
                print(f'  WARN: series {"-".join(s["teams"])}: ESPN note "{note}" on {gid} but the stored matches say {s["after"][i]}')
    print(f'series: {len(series)} Round One series built, {checked} ESPN notes compared, {bad} disagree')


# ---------------------------------------------------------------- season

def stat(entry, name):
    for s in entry.get('stats') or []:
        if s.get('name') == name:
            return s
    return {}


def band_of(note):
    if not note:
        return None
    if 'Wild Card' in note:
        return 'wildcard'
    if 'Round One' in note or 'Playoffs' in note:
        return 'playoff'
    print(f'  WARN: unknown standings note "{note}"')
    return None


def form_by_team(finals):
    """Last five regular-season results per team (oldest first)."""
    seq = {}
    for g in sorted((g for g in finals if g.get('stage') == 'regular'), key=lambda g: (g['kickoff'], g['id'])):
        for side, other in (('home', 'away'), ('away', 'home')):
            a, b = g[side]['score'], g[other]['score']
            seq.setdefault(g[side]['team'], []).append('W' if a > b else 'L' if a < b else 'D')
    return {t: ''.join(r[-5:]) for t, r in seq.items()}


def parse_standings(data, season, forms):
    kids = data.get('children') or []
    if len(kids) != 2:
        raise ValueError(f'expected two conferences, got {len(kids)}')
    rows = []
    for kid in kids:
        conf = CONF_OF.get(kid.get('name'))
        table = kid['standings']
        if conf is None or table.get('season') != season:
            raise ValueError(f'unexpected conference {kid.get("name")!r} / season {table.get("season")}')
        part = []
        for e in table['entries']:
            def n(name):
                return int(round(float(stat(e, name)['value'])))
            note = (e.get('note') or {}).get('description')
            t = e['team']['abbreviation']
            part.append({'rank': n('rank'), 'conf': conf, 'team': t, 'name': e['team'].get('displayName'), 'played': n('gamesPlayed'),
                         'wins': n('wins'), 'draws': n('ties'), 'losses': n('losses'), 'gf': n('pointsFor'), 'ga': n('pointsAgainst'),
                         'gd': n('pointsFor') - n('pointsAgainst'), 'points': n('points'), 'deducted': n('deductions') if stat(e, 'deductions') else 0,
                         'form': forms.get(t, ''), 'note': note, 'band': band_of(note)})
        if len(part) != 15 or sorted(r['rank'] for r in part) != list(range(1, 16)):
            raise ValueError(f'{conf}: expected 15 teams ranked 1..15, got {len(part)}')
        rows += sorted(part, key=lambda r: r['rank'])
    teams = {r['team'] for r in rows}
    if len(rows) != 30 or teams != TEAMS:
        raise ValueError(f'expected the 30 known teams, got {len(rows)} (unknown: {sorted(teams - TEAMS)}, missing: {sorted(TEAMS - teams)})')
    if any(r['wins'] + r['draws'] + r['losses'] != r['played'] for r in rows):
        raise ValueError('W + D + L is not games played')
    if any(r['points'] != 3 * r['wins'] + r['draws'] - r['deducted'] for r in rows):
        raise ValueError('points are not 3W + D')
    if sum(r['wins'] for r in rows) != sum(r['losses'] for r in rows) or sum(r['gf'] for r in rows) != sum(r['ga'] for r in rows):
        raise ValueError('wins do not balance losses, or goals for do not balance goals against')
    if not any(r['played'] for r in rows):
        raise ValueError('no matches played yet')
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
            team = (a.get('team') or {}).get('abbreviation')
            p = person(a, team, None, count=False)
            rows.append({'rank': rank, 'id': p['id'], 'player_id': p['player_id'], 'name': p['name'], 'team': team, 'value': value})
        if not rows:
            raise ValueError(f'no {label} leaders')
        out['goals' if key == 'goalsLeaders' else 'assists'] = {'label': label, 'rows': rows}
    return out


def match_row(g):
    row = {'id': g['id'], 'date': espn.us_day(g['kickoff']), 'kickoff': g['kickoff'], 'conf': g.get('conf'),
           'home': g['home']['team'], 'away': g['away']['team'], 'state': 'final',
           'hs': g['home']['score'], 'as': g['away']['score'], 'decided': g.get('decided')}
    if g.get('shootout'):
        row['shootout'] = {'home': g['shootout']['home'], 'away': g['shootout']['away']}
    if g.get('note'):
        row['note'] = g['note']
    return row


def pending_row(ev):
    comp = ev['competitions'][0]
    t = sides(comp)
    stage, conf = stage_of(ev)
    row = {'id': ev['id'], 'date': espn.us_day(ev['date']), 'kickoff': ev['date'], 'conf': conf, 'home': t['home']['team']['abbreviation'],
           'away': t['away']['team']['abbreviation'], 'state': 'pending'}
    if note_of(comp):
        row['note'] = note_of(comp)
    return row


def playoffs_block(finals, pending):
    """Every playoff match by stage (finals from the stored days, plus the shown unplayed ones), the Round One series
    from the stored matches."""
    rounds = []
    series = build_series(finals)
    for stage in PLAYOFF_STAGES:
        rows = [match_row(g) for g in finals if g.get('stage') == stage] + \
               [pending_row(ev) for ev in pending if stage_of(ev)[0] == stage and ev['id'] not in {g['id'] for g in finals}]
        if not rows:
            continue
        rows.sort(key=lambda r: (r['kickoff'], r['id']))
        rnd = {'stage': stage, 'label': STAGE_LABEL[stage], 'matches': rows}
        if stage == 'round_one':
            rnd['series'] = sorted(series, key=lambda s: (s['conf'] or '', s['teams']))
        rounds.append(rnd)
    return {'rounds': rounds}, series


def stored_finals(season):
    days = espn.stored_days(SPORT, season)
    return [g for d in sorted(days) for g in days[d]['games']]


def update_season(season):
    path = os.path.join(OUT_DIR, f'season_{season}.json')
    old = load_json(path) or {}
    new = espn.without_stamp(old)
    new.update(season=season, label=str(season))
    today = utc_now('%Y-%m-%d')
    finals = stored_finals(season)
    try:
        rows = parse_standings(get_json(STANDINGS_URL.format(season=season)), season, form_by_team(finals))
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
    try:
        play, series = playoffs_block(finals, [ev for ev in seen_pending.values() if ev.get('season', {}).get('year') == season])
        if play['rounds'] or old.get('playoffs'):
            # keep the stored block when the matches in hand are fewer than stored (a failed discovery month)
            if not play['rounds'] and old.get('playoffs'):
                play = old['playoffs']
            elif old.get('playoffs'):
                have = {m['id'] for r in play['rounds'] for m in r['matches']}
                lost = [m for r in old['playoffs']['rounds'] for m in r['matches'] if m['state'] == 'final' and m['id'] not in have]
                if lost:
                    print(f'GUARD: playoffs: {len(lost)} stored final matches missing; keeping the old playoffs block')
                    play = old['playoffs']
            new['playoffs'] = play
            check_series(series, [g for g in finals])
    except Exception as ex:
        print(f'GUARD: playoffs: {type(ex).__name__}: {ex}; keeping the old playoffs')
    if not (new.get('standings') or new.get('leaders') or new.get('playoffs')):
        return
    if not write_if_changed(path, new, old, one_line_rows=True):
        print('season file: unchanged')
        return
    print(f'season file: wrote {os.path.basename(path)}')


def report():
    total = sum(IDS.rows.values())
    if total:
        linked = IDS.rows['linked']
        print(f'players: {linked}/{total} lineup rows linked to a master player_id ({100 * linked / total:.1f}%)')
        ids_hit = sum(1 for v in IDS.ids.values() if v[2])
        print(f'  unique ESPN players: {ids_hit}/{len(IDS.ids)} in mls_players_master.json')
        if IDS.unlinked:
            print(f'  not in the master, left unlinked ({len(IDS.unlinked)} players):')
            for (n, t), k in sorted(IDS.unlinked.items()):
                print(f'    {n} ({t}) x{k}')
        for i, (a, b) in sorted(IDS.suspect.items()):
            print(f'  WARN: id {i}: ESPN "{a}" but the master says "{b}"')
    if seen_stages:
        print(f'stages shown: {dict(seen_stages)}')
    if unknown_codes:
        print(f'dropped (not one of our 30 clubs): {dict(unknown_codes)}')
    for k, v in sorted(dropped.items(), key=str):
        print(f'dropped ({k[0]}): {k[1]} x{v}')


def relink_stored():
    """Offline: re-point every stored player_id at the CURRENT master (ESPN id when he is in it, else null), in the day
    and season files. Needed when the master's roster changes (new season: departed players drop out)."""
    changed = 0

    def walk(o):
        n = 0
        if isinstance(o, dict):
            if 'id' in o and 'player_id' in o:
                want = str(o['id']) if str(o['id']) in MASTER_IDS else None
                if o['player_id'] != want:
                    o['player_id'] = want
                    n += 1
            for v in o.values():
                n += walk(v)
        elif isinstance(o, list):
            for v in o:
                n += walk(v)
        return n

    for path in sorted(glob.glob(os.path.join(OUT_DIR, 'day_*.json')) + glob.glob(os.path.join(OUT_DIR, 'season_*.json'))):
        obj = load_json(path)
        n = walk(obj)
        if n:
            write_json(path, obj, one_line_rows=os.path.basename(path).startswith('day_'))
            changed += n
            print(f'relinked {n} id(s) in {os.path.basename(path)}')
    print(f'relink: {changed} player_id value(s) changed')


def main():
    ap = argparse.ArgumentParser(description='Refresh MLS ReView data.')
    ap.add_argument('--refetch-all', action='store_true', help='re-fetch every day of the season')
    ap.add_argument('--relink', action='store_true', help='offline: re-point stored player_ids at the current master, nothing is fetched')
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    master = load_json(MASTER_PATH)
    if not master or len(master) < 800:
        print('GUARD: mls_players_master.json missing or too small; keeping existing review files')
        return
    MASTER_IDS.update({str(k): v for k, v in (master.items() if isinstance(master, dict) else ((p['player_id'], p) for p in master))})
    TEAMS.update(p['team_abbreviation'] for p in MASTER_IDS.values() if p.get('team_abbreviation'))
    if len(TEAMS) != 30:
        print(f'GUARD: the master has {len(TEAMS)} clubs, not 30; keeping existing review files')
        return
    if args.relink:
        relink_stored()
        return
    try:
        season = int(get_json('scoreboard')['season']['year'])
    except Exception as ex:
        print(f'GUARD: {type(ex).__name__}: {ex}; keeping existing review files')
        return
    try:
        espn.update_days(SPORT, season, args.refetch_all)
    except Exception as ex:
        print(f'GUARD: days: {type(ex).__name__}: {ex}; keeping existing files')
    try:
        update_season(season)
    except Exception as ex:
        print(f'GUARD: season: {type(ex).__name__}: {ex}; keeping existing files')
    report()


if __name__ == '__main__':
    main()
    sys.exit(0)
