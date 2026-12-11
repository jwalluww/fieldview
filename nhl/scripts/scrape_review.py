"""
ReView (NHL): daily "what happened" data + season-to-date data from ESPN's public site API.

Writes into nhl/data/review/:
  day_<YYYY-MM-DD>.json  one per US Eastern game day with at least one final game (or, once the date has
                         passed, nothing but postponed games). Same rules as the NBA (partial: true,
                         games_remaining, pending[]; postponed[] settled with no score).
  index.json             {season, label, latest_day, current_day, next_day, days{date: {final, pending,
                         postponed}}, last_changed}
  season_<season>.json   standings (32 teams), the playoff picture (computed here) and ESPN's stat leaders.
Day discovery, partial / postponed days, the keep-old guards and index.json are shared with the NBA
(shared/scripts/espn_review.py, DaySport). Any failure keeps the old files (exit 0).

Kept: regular season only (season type 2), with outdoor / international games (Global Series, Winter
Classic, Heritage Classic...) carrying ESPN's note and the neutral-site flag. Dropped: preseason and any game
with a side outside our 32 teams (logged).
Scores are ESPN's: a shootout adds 1 goal to the winner. `decided` is reg | ot | so; the box score's goals
never include shootout goals (ESPN's own), and shootout goals are kept apart from scoring[] in shootout[].
Records are the scoreboard's, which ESPN serves as of each game (W-L-OTL; checked against our own count
from the stored finals on the 2026-12-11 backfill).
Player ids: ESPN athlete ids (`id`) plus our NHL player_id (`player_id`, NHL API id) mapped by name + team,
then unique name league-wide with the same position group; null when not in nhl_players_master.json.

Usage: python nhl/scripts/scrape_review.py [--refetch-all]
"""
import argparse, os, sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shared', 'scripts'))
sys.path.insert(0, os.path.join(ROOT, 'nhl', 'scripts'))
import espn_review as espn
from espn_review import load_json, sides, utc_now, write_if_changed
from name_utils import NHL_NAME_ALIASES, normalize_for_matching

OUT_DIR = os.path.join(ROOT, 'nhl', 'data', 'review')
MASTER_PATH = os.path.join(ROOT, 'nhl', 'data', 'nhl_players_master.json')
BASE = 'https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/'
STANDINGS_URL = ('https://site.api.espn.com/apis/v2/sports/hockey/nhl/standings'
                 '?level=3&season={season}&seasontype=2')
LEADERS_URL = ('https://site.api.espn.com/apis/site/v3/sports/hockey/nhl/leaders'
               '?season={season}&seasontype=2')
TIMEOUT, RETRIES = 40, 2
# ESPN abbreviation -> ours (everything else is identical)
TEAM_MAP = {'LA': 'LAK', 'NJ': 'NJD', 'SJ': 'SJS', 'TB': 'TBL'}
TEAMS = set('ANA BOS BUF CAR CBJ CGY CHI COL DAL DET EDM FLA LAK MIN MTL NJD NSH NYI NYR OTT PHI PIT SEA SJS '
            'STL TBL TOR UTA VAN VGK WPG WSH'.split())
SEASON_TYPES = {2}  # regular season (1 = preseason, 3 = playoffs: not yet)
TEAM_STAT_KEYS = ['shotsTotal', 'powerPlayGoals', 'powerPlayOpportunities', 'powerPlayPct', 'shortHandedGoals',
                  'shootoutGoals', 'faceoffsWon', 'faceoffPercent', 'hits', 'blockedShots', 'takeaways',
                  'giveaways', 'penalties', 'penaltyMinutes']
BOX_GROUPS = [('forwards', 'forwards', 'skaters'), ('defenses', 'defense', 'skaters'), ('goalies', 'goalies', 'goalies')]
NEEDED_LABELS = {'skaters': {'G', 'A', 'S', '+/-', 'TOI', 'PIM'}, 'goalies': {'GA', 'SA', 'SV', 'TOI'}}
LEADER_CATS = ['goals', 'assists', 'points', 'plusMinus', 'avgGoalsAgainst', 'savePct', 'wins', 'shutouts',
               'penaltyMinutes']
TOP_N = 10
DIVISION_SEEDS, WILD_CARDS = 3, 2
POS_GROUP = {'C': 'F', 'LW': 'F', 'RW': 'F', 'L': 'F', 'R': 'F', 'F': 'F', 'D': 'D', 'G': 'G'}

unknown_codes = Counter()


def get_json(path):
    url = path if path.startswith('https://') else BASE + path
    return espn.get_json(url, timeout=TIMEOUT, retries=RETRIES)


def code(abbr):
    return TEAM_MAP.get(abbr, abbr)


# ---------------------------------------------------------------- players

def name_keys(name):
    """Matching keys for a name: the folded full name, then the same without single-letter tokens
    (ESPN's "Elias N. Pettersson")."""
    name = NHL_NAME_ALIASES.get(name, name) or ''
    full = normalize_for_matching(name)
    bare = normalize_for_matching(' '.join(t for t in name.split() if len(t.rstrip('.')) > 1))
    return [k for k in dict.fromkeys([full, bare]) if k]


class Mapper:
    """ESPN athlete -> our player_id (nhl_players_master.json). Tiers: name + team (accent-folded, middle
    initials dropped), ties broken by position group (F / D / G) then jersey; then a unique name league-wide
    that must agree on position group and not already belong to another ESPN id; then the same last name and
    first initial on the team with the same position group, if unique. Anything else: None."""

    def __init__(self, path=MASTER_PATH):
        master = load_json(path) or {}
        self.players = list(master.values()) if isinstance(master, dict) else list(master)
        self.by_name_team, self.by_name, self.by_last_team = {}, {}, {}
        for p in self.players:
            for k in name_keys(p.get('name')):
                self.by_name_team.setdefault((k, p.get('team_abbr')), []).append(p)
                self.by_name.setdefault(k, []).append(p)
            parts = (p.get('name') or '').split()
            if len(parts) >= 2:
                key = (normalize_for_matching(parts[-1]), normalize_for_matching(parts[0])[:1], p.get('team_abbr'))
                self.by_last_team.setdefault(key, []).append(p)
        self.memo, self.claimed, self.by_espn = {}, {}, {}
        self.stats = Counter()
        self.unmatched = Counter()

    @staticmethod
    def group(p):
        return POS_GROUP.get(p.get('position_code'))

    def _pick(self, cands, group, jersey):
        cands = list({p['player_id']: p for p in cands}.values())
        if len(cands) > 1 and group:
            cands = [p for p in cands if self.group(p) == group] or cands
        if len(cands) > 1 and jersey:
            cands = [p for p in cands if str(p.get('jersey_number')) == str(jersey)] or cands
        return cands[0] if len(cands) == 1 else None

    def _find(self, espn_id, name, team, pos, jersey):
        group = POS_GROUP.get(pos or '')
        keys = name_keys(name)
        for k in keys:
            cands = self.by_name_team.get((k, team))
            if cands:
                p = self._pick(cands, group, jersey)
                return (p, 'name_team') if p else (None, 'ambiguous')
        for k in keys:
            cands = list({p['player_id']: p for p in self.by_name.get(k, [])}.values())
            if len(cands) == 1 and group and self.group(cands[0]) == group:
                owner = self.claimed.get(cands[0]['player_id'])
                if owner is None or owner == espn_id:
                    return cands[0], 'name_unique'
        parts = (name or '').split()
        if len(parts) >= 2 and group:
            key = (normalize_for_matching(parts[-1]), normalize_for_matching(parts[0])[:1], team)
            cands = [p for p in self.by_last_team.get(key, []) if self.group(p) == group]
            if len(cands) == 1:
                return cands[0], 'last_initial_team'
        return None, 'unmatched'

    def player_id(self, espn_id, name, team, pos=None, jersey=None, count=True):
        if not count and espn_id in self.by_espn:  # scoring plays: reuse the box score's answer for this id
            return self.by_espn[espn_id]
        key = (espn_id, name, team)
        if key not in self.memo:
            p, how = self._find(espn_id, name, team, pos, jersey)
            self.memo[key] = (p['player_id'] if p else None, how)
            if p and espn_id:
                self.claimed.setdefault(p['player_id'], espn_id)
        pid, how = self.memo[key]
        if count and espn_id:
            self.by_espn[espn_id] = pid
        if count:
            self.stats[how] += 1
            if pid is None:
                self.unmatched[(name, team)] += 1
        return pid


MAPPER = None


def mapper():
    global MAPPER
    if MAPPER is None:
        MAPPER = Mapper()
    return MAPPER


def person(a, team, count=True):
    """{id, player_id, name} for an ESPN athlete object."""
    pos = a.get('position')
    pos = pos.get('abbreviation') if isinstance(pos, dict) else pos
    espn_id = str(a['id']) if a.get('id') else None
    name = a.get('displayName') or a.get('fullName') or a.get('shortName')
    return {'id': espn_id, 'player_id': mapper().player_id(espn_id, name, team, pos, a.get('jersey'), count),
            'name': name}


# ---------------------------------------------------------------- games

def note_of(comp):
    return next((n['headline'] for n in comp.get('notes') or [] if n.get('headline')), None)


def shown(ev):
    comp = ev['competitions'][0]
    if (ev.get('season') or {}).get('type') not in SEASON_TYPES:
        return False
    codes = [code(c['team'].get('abbreviation')) for c in comp['competitors']]
    bad = [c for c in codes if c not in TEAMS]
    if bad:
        unknown_codes.update(bad)
        return False
    return True


def decided_of(comp):
    detail = (comp['status']['type'].get('detail') or '').upper()
    if detail.endswith('/SO'):
        return 'so'
    return 'ot' if 'OT' in detail.split('/')[-1] else 'reg'


def parse_box(summary, home_code):
    """boxscore.players -> (labels {skaters, goalies}, {home|away: {forwards, defense, goalies}}).
    (None, None) when ESPN has no box score."""
    labels, box = {}, {}
    for t in (summary.get('boxscore') or {}).get('players') or []:
        team = code(t['team']['abbreviation'])
        blocks = {b.get('name'): b for b in t.get('statistics') or []}
        out = {}
        for espn_name, key, kind in BOX_GROUPS:
            block = blocks.get(espn_name) or {}
            got = block.get('labels') or []
            athletes = block.get('athletes') or []
            if not athletes:
                out[key] = []
                continue
            if not NEEDED_LABELS[kind] <= set(got) or (labels.get(kind) and got != labels[kind]):
                raise ValueError(f'unexpected {espn_name} columns {got}')
            labels[kind] = got
            rows = []
            for row in athletes:
                a = row.get('athlete') or {}
                stats = row.get('stats') or []
                if not stats:
                    continue  # dressed but no line (not seen so far)
                if len(stats) != len(got):
                    raise ValueError(f'{a.get("displayName")}: {len(stats)} stats for {len(got)} columns')
                p = person(a, team)
                pos = a.get('position')
                rows.append({'id': p['id'], 'player_id': p['player_id'], 'name': p['name'],
                             'pos': pos.get('abbreviation') if isinstance(pos, dict) else pos, 'stats': stats})
            out[key] = rows
        box['home' if team == home_code else 'away'] = out
    if sorted(box) != ['away', 'home'] or sorted(labels) != ['goalies', 'skaters'] \
            or not all(v['goalies'] and (v['forwards'] or v['defense']) for v in box.values()):
        return None, None
    return labels, {'home': box['home'], 'away': box['away']}


def parse_scoring(summary, team_by_id, decided):
    """Scoring plays -> (scoring[], shootout[]). Shootout goals (period 'SO') never go into scoring[]."""
    scoring, shootout = [], []
    for p in summary.get('plays') or []:
        if not p.get('scoringPlay'):
            continue
        period = p.get('period') or {}
        team = team_by_id.get(str((p.get('team') or {}).get('id')))
        parts = p.get('participants') or []
        scorer = next((x for x in parts if x.get('type') == 'scorer'), None)
        who = person(scorer['athlete'], team, count=False) if scorer and scorer.get('athlete') else None
        if period.get('displayValue') == 'SO' or (decided == 'so' and (period.get('number') or 0) >= 5):
            shootout.append({'team': team, 'scorer': who, 'text': p.get('text')})
            continue
        scoring.append({'period': period.get('number'), 'clock': (p.get('clock') or {}).get('displayValue'),
                        'team': team, 'strength': (p.get('strength') or {}).get('abbreviation'),
                        'scorer': who,
                        'assists': [person(x['athlete'], team, count=False) for x in parts
                                    if x.get('type') == 'assister' and x.get('athlete')],
                        'text': p.get('text'), 'away': p.get('awayScore'), 'home': p.get('homeScore')})
    return scoring, shootout


def parse_game(ev, summary):
    """-> (box labels or None, game). Raises when the summary is unusable."""
    comp = ev['competitions'][0]
    teams = sides(comp)
    decided = decided_of(comp)
    out = {'id': ev['id'], 'start': ev['date'], 'status': comp['status']['type']['detail'], 'decided': decided,
           'note': note_of(comp), 'neutral': bool(comp.get('neutralSite')),
           'venue': (comp.get('venue') or {}).get('fullName')}
    team_by_id = {}
    for side in ('home', 'away'):
        c = teams[side]
        team_by_id[str(c['team']['id'])] = code(c['team']['abbreviation'])
        record = next((r.get('summary') for r in c.get('records') or [] if r.get('type') in ('total', 'ytd')), None)
        out[side] = {'team': code(c['team']['abbreviation']), 'name': c['team'].get('displayName'),
                     'score': int(c['score']), 'winner': bool(c.get('winner')),
                     'linescore': [int(float(l['value'])) for l in c.get('linescores') or []], 'record': record}
    ts = {}
    for t in summary['boxscore']['teams']:
        side = 'home' if code(t['team']['abbreviation']) == out['home']['team'] else 'away'
        stats = {s['name']: s.get('displayValue') for s in t.get('statistics') or []}
        ts[side] = {k: stats[k] for k in TEAM_STAT_KEYS if k in stats}
    if not (ts.get('home') and ts.get('away')):
        raise ValueError(f'game {ev["id"]}: no team stats')
    out['team_stats'] = {'home': ts['home'], 'away': ts['away']}
    labels, out['box'] = parse_box(summary, out['home']['team'])
    out['scoring'], out['shootout'] = parse_scoring(summary, team_by_id, decided)
    repair_linescore(out)
    out['highlights'] = espn.highlights(summary, comp)
    return labels or None, out


def repair_linescore(game):
    """ESPN's per-period linescore sometimes misses a goal (DET 5 with [2, 2, 0] on 2026-10-06) while its scoring
    plays add up. When a side's linescore does not sum to its score and the scoring plays do, rebuild both sides
    from the plays (the shootout column, if any, = 1 for the winner)."""
    so = game['decided'] == 'so'
    if all(sum(game[s]['linescore']) == game[s]['score'] for s in ('home', 'away')):
        return
    periods = max([3] + [p['period'] or 0 for p in game['scoring']] + ([4] if game['decided'] != 'reg' else []))
    rebuilt = {}
    for side in ('home', 'away'):
        t = game[side]
        line = [sum(1 for p in game['scoring'] if p['team'] == t['team'] and p['period'] == i + 1) for i in range(periods)]
        if so:
            line.append(1 if t['winner'] else 0)
        if sum(line) != t['score']:
            print(f'  WARN: game {game["id"]} {t["team"]}: linescore {t["linescore"]} and scoring plays disagree with {t["score"]}')
            return
        rebuilt[side] = line
    print(f'  game {game["id"]}: ESPN linescore did not add up; rebuilt from the scoring plays')
    for side, line in rebuilt.items():
        game[side]['linescore'] = line


class NHL(espn.DaySport):
    out_dir = OUT_DIR
    first_month = 9  # the regular season starts in late September / early October
    time_key = 'start'
    empty_labels = {}

    def get_json(self, path):
        return get_json(path)

    def shown(self, ev):
        return shown(ev)

    def unplayed_fields(self, ev):
        comp = ev['competitions'][0]
        return {'note': note_of(comp), 'neutral': bool(comp.get('neutralSite'))}

    def team(self, competitor):
        return code(competitor['team']['abbreviation'])

    def parse_game(self, ev, summary):
        return parse_game(ev, summary)

    def box_rows(self, game):
        return sum(len(rows) for s in ('home', 'away') for rows in game['box'][s].values())

    def check_game(self, game, labels):
        gi = labels['skaters'].index('G')
        for side in ('home', 'away'):
            t = game[side]
            goals = sum(int(r['stats'][gi]) for k in ('forwards', 'defense') for r in game['box'][side][k]
                        if r['stats'][gi].isdigit())
            # ESPN's goalie lines have no G column: a goalie's (empty-net) goal is only in the scoring plays
            keepers = {r['id'] for r in game['box'][side]['goalies']}
            goals += sum(1 for s in game['scoring'] if s['team'] == t['team'] and (s['scorer'] or {}).get('id') in keepers)
            expected = t['score'] - (1 if game['decided'] == 'so' and t['winner'] else 0)
            plays = sum(1 for s in game['scoring'] if s['team'] == t['team'])
            if goals != expected or plays != expected:
                print(f'  WARN: game {game["id"]} {t["team"]}: box goals {goals}, scoring plays {plays}, '
                      f'final {t["score"]} ({game["decided"]})')


SPORT = NHL()


# ---------------------------------------------------------------- season

def parse_standings(data, season):
    rows = []
    for conf in data['children']:
        for div in conf['children']:
            table = div['standings']
            if table.get('season') != season or table.get('seasonType') != 2:
                raise ValueError(f'standings are for season {table.get("season")} type {table.get("seasonType")}')
            for e in table['entries']:
                st = {x['name']: x for x in e['stats']}

                def num(name):
                    return int(round(float(st[name]['value'])))

                def shown_(name):
                    x = st.get(name) or {}
                    return x.get('summary') or x.get('displayValue')

                gp, pts = num('gamesPlayed'), num('points')
                rows.append({'team': code(e['team']['abbreviation']), 'name': e['team'].get('displayName'),
                             'conference': conf['abbreviation'],
                             'division': div['name'].replace(' Division', ''),
                             'gp': gp, 'wins': num('wins'), 'losses': num('losses'), 'otl': num('otLosses'),
                             'points': pts, 'points_pct': round(pts / (2 * gp), 3) if gp else 0.0,
                             'rw': num('regWins'), 'row': num('rotWins'),
                             'gf': num('pointsFor'), 'ga': num('pointsAgainst'),
                             'diff': num('pointsFor') - num('pointsAgainst'),
                             'streak': shown_('streak'), 'l10': shown_('Last Ten Games'), 'home': shown_('Home'),
                             'road': shown_('Road'), 'clincher': shown_('clincher'),
                             'div_rank': None, 'conf_rank': None})
    teams = {r['team'] for r in rows}
    divisions = [r['division'] for r in rows]
    if len(rows) != 32 or teams != TEAMS:
        raise ValueError(f'expected the 32 known teams, got {len(rows)} (unknown: {sorted(teams - TEAMS)})')
    if len(set(divisions)) != 4 or any(divisions.count(d) != 8 for d in set(divisions)):
        raise ValueError('expected 4 divisions of 8')
    if sorted({r['conference'] for r in rows}) != ['East', 'West']:
        raise ValueError('expected East and West')
    if sum(r['wins'] for r in rows) != sum(r['losses'] + r['otl'] for r in rows):
        raise ValueError('wins do not balance losses + OT losses')
    if any(r['points'] != 2 * r['wins'] + r['otl'] or r['gp'] != r['wins'] + r['losses'] + r['otl'] for r in rows):
        raise ValueError('points or games played do not add up')
    if not any(r['wins'] for r in rows):
        raise ValueError('no games played yet')
    rows.sort(key=lambda r: (r['conference'], r['division'], rank_key(r)))
    for group in ('division', 'conference'):
        ranks = {}
        for r in sorted(rows, key=lambda r: (r[group], rank_key(r))):
            ranks[r[group]] = r['div_rank' if group == 'division' else 'conf_rank'] = ranks.get(r[group], 0) + 1
    return rows


def rank_key(r):
    """Points, then points %, regulation wins, regulation + OT wins, wins, goal differential (not the full NHL
    tiebreakers), then the team code so the order is stable."""
    return (-r['points'], -r['points_pct'], -r['rw'], -r['row'], -r['wins'], -r['diff'], r['team'])


def playoff_picture(rows):
    """Top 3 of each division + 2 wild cards per conference, by rank_key. Always computed by us."""
    out = {}
    for conf in ('East', 'West'):
        table = sorted((r for r in rows if r['conference'] == conf), key=rank_key)
        divs = sorted({r['division'] for r in table})
        leaders = {d: [r['team'] for r in table if r['division'] == d][:DIVISION_SEEDS] for d in divs}
        taken = {t for ts in leaders.values() for t in ts}
        rest = [r['team'] for r in table if r['team'] not in taken]
        out[conf] = {'seeded_by': 'computed', 'divisions': leaders, 'wild_card': rest[:WILD_CARDS],
                     'hunt': rest[WILD_CARDS:WILD_CARDS + 4]}
    return out


def parse_leaders(data, season):
    req = data['requestedSeason']
    if req.get('year') != season or (req.get('type') or {}).get('type') != 2:
        raise ValueError('leaders are not for this regular season')
    cats = {c['name']: c for c in data['leaders']['categories']}
    out = {}
    for key in LEADER_CATS:
        try:
            cat = cats.get(key) or {}
            rows = []
            for e in (cat.get('leaders') or [])[:TOP_N]:  # ESPN's order (lower is better for GAA)
                a = e['athlete']
                team = code((e.get('team') or {}).get('abbreviation'))
                value = float(e['value'])
                rank = rows[-1]['rank'] if rows and rows[-1]['value'] == value else len(rows) + 1
                p = person(a, team, count=False)
                rows.append({'rank': rank, 'id': p['id'], 'player_id': p['player_id'], 'name': p['name'],
                             'team': team, 'pos': (a.get('position') or {}).get('abbreviation'),
                             'value': value, 'display': e.get('displayValue')})
        except (KeyError, TypeError, ValueError) as ex:
            print(f'  WARN: leaders category {key}: {type(ex).__name__}: {ex}; keeping any old rows')
            continue
        if rows:
            out[key] = {'label': cat.get('displayName') or key, 'abbr': cat.get('abbreviation'), 'rows': rows}
        else:
            print(f'  WARN: leaders category {key} is empty; keeping any old rows')
    if not out:
        raise ValueError('no leader categories')
    return out


def update_season(season):
    """Standings (+ playoff picture) and leaders each keep their old content when their fetch fails.
    The file is rewritten only when content changes."""
    path = os.path.join(OUT_DIR, f'season_{season}.json')
    old = load_json(path) or {}
    new = espn.without_stamp(old)
    new.update(season=season, label=SPORT.season_label(season))
    today = utc_now('%Y-%m-%d')
    try:
        rows = parse_standings(get_json(STANDINGS_URL.format(season=season)), season)
        picture = playoff_picture(rows)
        if rows != old.get('standings') or picture != old.get('picture'):
            new.update(standings=rows, picture=picture, standings_updated=today)
        print(f'standings: {len(rows)} teams')
    except Exception as ex:
        print(f'GUARD: standings: {type(ex).__name__}: {ex}; keeping the old standings')
    try:
        found = parse_leaders(get_json(LEADERS_URL.format(season=season)), season)
        merged = {**(old.get('leaders') or {}), **found}
        if merged != old.get('leaders'):
            new.update(leaders=merged, leaders_updated=today)
        print(f'leaders: {len(found)}/{len(LEADER_CATS)} categories')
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
    hit = total - m.stats['unmatched'] - m.stats['ambiguous']
    print(f'players: {hit}/{total} box rows mapped to player_id ({100 * hit / total:.1f}%), tiers {dict(m.stats)}')
    if m.unmatched:
        top = ', '.join(f'{n} ({t}) x{k}' for (n, t), k in m.unmatched.most_common(15))
        print(f'  unmatched: {len(m.unmatched)} players, e.g. {top}')
    if unknown_codes:
        print(f'  WARN: dropped games with unknown ESPN team codes: {dict(unknown_codes)}')


def main():
    ap = argparse.ArgumentParser(description='Refresh NHL ReView data.')
    ap.add_argument('--refetch-all', action='store_true', help='re-fetch every game day of the season')
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    try:
        season = int(get_json('scoreboard')['season']['year'])
    except Exception as ex:
        print(f'GUARD: {type(ex).__name__}: {ex}; keeping existing review files')
        return
    for name, step in (('days', lambda: espn.update_days(SPORT, season, args.refetch_all)),
                       ('season', lambda: update_season(season))):
        try:
            step()
        except Exception as ex:
            print(f'GUARD: {name}: {type(ex).__name__}: {ex}; keeping existing files')
    report_mapping()


if __name__ == '__main__':
    main()
    sys.exit(0)
