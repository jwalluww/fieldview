"""
ReView (MLB): day-by-day "what happened" data + standings, the postseason and stat leaders, from ESPN's public site API.

Writes into mlb/data/review/:
  day_<YYYY-MM-DD>.json  one per US Eastern day with at least one final game (the shared day pipeline in
                         shared/scripts/espn_review.py: partial days carry partial / games_remaining / pending[];
                         postponed, canceled and suspended games are listed in postponed[] with no score, and a
                         makeup appears on its own date under a new id). Doubleheaders are two games, in start order.
  index.json             {season, label, latest_day, current_day, next_day, days{date: {final, pending, postponed}}, last_changed}
  season_<year>.json     (one calendar year) standings (6 divisions of 5), the postseason by round with each series
                         built from the stored games, and stat leaders.

Kept: season types 2 (regular) and 3 (postseason). Dropped: spring training and the All-Star game (AL vs NL).
Stages: regular | wild_card | ds | cs | ws, from ESPN's notes ("ALDS - Game 1"). Records are ESPN's scoreboard records
(checked against our own count from the stored finals; see check_records). 2B / 3B columns are not in ESPN's box
score: they are counted from its plays and left blank for a team whose count disagrees with ESPN's team total.

Player ids: ESPN's athlete ids (`id`) plus our player_id (the MLBAM id) from mlb_players_master.json. ESPN carries no
MLBAM id anywhere (summary and core athlete records checked 2026-12-12), so players are matched by name: name + team
at the game, then name + another team the same ESPN athlete played for (traded players), then a unique name
league-wide. A batting row only matches a hitter or two-way player, a pitching row a pitcher or two-way player. A
stored player_id is kept for that ESPN id (--remap recomputes them all).

Off-season: nothing is written and nothing changes, so the job does not commit; the first 2027 regular-season final
starts season_2027.json and the index switches to it. Any failure keeps the old files (exit 0).

Usage: python mlb/scripts/scrape_review.py [--refetch-all] [--season YEAR] [--backfill] [--max-minutes N] [--remap]
  --backfill     look at every month of the season but skip days already stored (resumable after an interruption)
  --max-minutes  stop cleanly before starting a new day once N minutes have passed
"""
import argparse, glob, os, re, sys, time, unicodedata
from collections import Counter
from datetime import date

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shared', 'scripts'))
import espn_review as espn
from espn_review import load_json, sides, utc_now, write_if_changed, write_json

OUT_DIR = os.path.join(ROOT, 'mlb', 'data', 'review')
MASTER_PATH = os.path.join(ROOT, 'mlb', 'data', 'mlb_players_master.json')
BASE = 'https://site.api.espn.com/apis/site/v2/sports/baseball/mlb/'
STANDINGS_URL = 'https://site.api.espn.com/apis/v2/sports/baseball/mlb/standings?season={season}&level=3'
# no season parameter: ?season=&seasontype=2 has answered 500; the season it returns is checked instead
LEADERS_URL = 'https://site.api.espn.com/apis/site/v3/sports/baseball/mlb/leaders'
TIMEOUT, RETRIES = 45, 2
RETRY_WAIT = (10, 45)     # seconds before the 2nd and 3rd try of one request
MAX_FAILED_IN_A_ROW = 3   # requests that failed every try (429 / 5xx / network): stop the run
TEAM_MAP = {'ARI': 'AZ', 'CHW': 'CWS'}  # ESPN abbreviation -> ours (everything else is identical)
TEAMS = set('ATH ATL AZ BAL BOS CHC CIN CLE COL CWS DET HOU KC LAA LAD MIA MIL MIN NYM NYY PHI PIT SD SEA SF STL '
            'TB TEX TOR WSH'.split())
SEASON_TYPES = {2, 3}
STAGE_ORDER = ['regular', 'wild_card', 'ds', 'cs', 'ws']
STAGE_LABEL = {'regular': 'Regular season', 'wild_card': 'Wild Card Series', 'ds': 'Division Series',
               'cs': 'Championship Series', 'ws': 'World Series'}
WINS_NEEDED = {'wild_card': 2, 'ds': 3, 'cs': 4, 'ws': 4}
NOTE_STAGE = {'WC': 'wild_card', 'DS': 'ds', 'CS': 'cs'}
TYPE_STAGE = {'RD16': 'wild_card', 'QTR': 'ds', 'SEMI': 'cs', 'FINAL': 'ws'}  # competition type, if the note is unusual
ESPN_BATTING = ['H-AB', 'AB', 'R', 'H', 'RBI', 'HR', 'BB', 'K', '#P', 'AVG', 'OBP', 'SLG']
PITCHING = ['IP', 'H', 'R', 'ER', 'BB', 'K', 'HR', 'PC-ST', 'ERA', 'PC']
BOX_LABELS = {'batting': ESPN_BATTING + ['2B', '3B'], 'pitching': PITCHING}
TEAM_STATS = {'batting': ['atBats', 'runs', 'hits', 'doubles', 'triples', 'homeRuns', 'RBIs', 'walks', 'strikeouts',
                          'stolenBases', 'runnersLeftOnBase', 'totalBases'],
              'pitching': ['strikeouts', 'walks', 'hits', 'earnedRuns', 'homeRuns', 'pitches', 'strikes'],
              'fielding': ['errors', 'doublePlays']}
# ESPN name -> the master's name, where no rule connects them
ESPN_NAME_ALIASES = {'Alexander Cook': 'Alex Cook'}
# leader categories shown: ESPN's category name, our key, label
LEADER_CATS = [('avg', 'avg', 'Batting average'), ('homeRuns', 'hr', 'Home runs'), ('RBIs', 'rbi', 'Runs batted in'),
               ('hits', 'h', 'Hits'), ('runs', 'r', 'Runs'), ('stolenBases', 'sb', 'Stolen bases'), ('OPS', 'ops', 'OPS'),
               ('ERA', 'era', 'ERA'), ('wins', 'w', 'Wins'), ('saves', 'sv', 'Saves'),
               ('strikeouts', 'k', 'Strikeouts (pitching)'), ('WHIP', 'whip', 'WHIP')]
TOP_N = 10

unknown_codes = Counter()
warnings_seen = Counter()
seen_pending = {}     # shown, unplayed postseason events by id (the season file lists upcoming games)
REQUESTS = Counter()  # 'sent', 'failed'


class StopRun(BaseException):
    """ESPN keeps failing: stop cleanly (BaseException so that the per-day guards do not swallow it)."""


_failed_in_a_row = [0]


def get_json(path):
    url = path if path.startswith('https://') else BASE + path
    for attempt in range(RETRIES + 1):
        try:
            REQUESTS['sent'] += 1
            data = espn.get_json(url, timeout=TIMEOUT)
            _failed_in_a_row[0] = 0
            return data
        except (requests.RequestException, ValueError) as ex:
            REQUESTS['failed'] += 1
            status = getattr(getattr(ex, 'response', None), 'status_code', None)
            if status is not None and status < 500 and status != 429:
                raise  # a plain 4xx: trying again will not help
            if attempt < RETRIES:
                print(f'  request failed ({status or type(ex).__name__}); waiting {RETRY_WAIT[attempt]}s')
                time.sleep(RETRY_WAIT[attempt])
                continue
            _failed_in_a_row[0] += 1
            if _failed_in_a_row[0] >= MAX_FAILED_IN_A_ROW:
                raise StopRun(f'{MAX_FAILED_IN_A_ROW} requests in a row failed (last: {status or type(ex).__name__})')
            raise


def code(abbr):
    return TEAM_MAP.get(abbr, abbr)


def note_of(comp):
    notes = [n.get('headline') for n in comp.get('notes') or [] if n.get('headline')]
    return ' · '.join(notes) or None


def stage_of(ev):
    """(stage, league or None). Postseason notes look like "NLWC - Game 2" or "World Series - Game 1"."""
    if (ev.get('season') or {}).get('type') != 3:
        return 'regular', None
    comp = ev['competitions'][0]
    note = note_of(comp) or ''
    if note.startswith('World Series'):
        return 'ws', None
    m = re.match(r'^(AL|NL)(WC|DS|CS)\b', note)
    if m:
        return NOTE_STAGE[m.group(2)], m.group(1)
    stage = TYPE_STAGE.get((comp.get('type') or {}).get('abbreviation'))
    warnings_seen[f'postseason note "{note}" not understood (stage {stage})'] += 1
    return stage, None


# ---------------------------------------------------------------- players

def norm_name(n):
    """Lowercase, no accents / periods / apostrophes, hyphens -> spaces, no Jr./Sr./II-IV (as build_mlb_match.py)."""
    n = unicodedata.normalize('NFKD', n or '')
    n = ''.join(ch for ch in n if not unicodedata.combining(ch)).lower()
    n = re.sub(r"[.'’]", '', n).replace('-', ' ').replace('–', ' ')
    n = re.sub(r'\b(jr|sr|ii|iii|iv)\b', '', n)
    return ' '.join(n.split())


def name_keys(name):
    """The folded name, then without single-letter tokens (a middle initial on one side only)."""
    full = norm_name(ESPN_NAME_ALIASES.get(name, name))
    bare = ' '.join(t for t in full.split() if len(t) > 1)
    return [k for k in dict.fromkeys([full, bare]) if k]


class Mapper:
    """ESPN athlete -> our player_id (MLBAM). `known` holds the answer per ESPN id (from stored files and this run)."""

    def __init__(self, path=MASTER_PATH):
        master = load_json(path) or {}
        players = list(master.values()) if isinstance(master, dict) else list(master)
        self.size = len(players)
        self.by_id = {p['player_id']: p for p in players}
        self.by_name_team, self.by_name = {}, {}
        for p in players:
            for k in name_keys(p.get('name')):
                self.by_name_team.setdefault((k, p.get('team_abbr')), {})[p['player_id']] = p
                self.by_name.setdefault(k, {})[p['player_id']] = p
        self.known = {}  # espn id -> player_id

    @staticmethod
    def fits(p, roles):
        kind = p.get('player_type')
        return kind == 'two_way' or ('bat' in roles and kind == 'batter') or ('pit' in roles and kind == 'pitcher')

    def by_team(self, name, team, roles):
        """(player_id or None, 'name_team' | 'ambiguous' | None when nobody of that name fits there)."""
        for k in name_keys(name):
            cands = [p for p in self.by_name_team.get((k, team), {}).values() if self.fits(p, roles)]
            if cands:
                return (cands[0]['player_id'], 'name_team') if len(cands) == 1 else (None, 'ambiguous')
        return None, None

    def unique(self, name, roles):
        for k in name_keys(name):
            everyone = self.by_name.get(k, {})
            cands = [p for p in everyone.values() if self.fits(p, roles)]
            if cands:
                return cands[0]['player_id'] if len(everyone) == 1 else None
        return None

    def lookup(self, espn_id, name, team, roles):
        """One row's answer while parsing: the known id, else name + team, else a unique name."""
        if espn_id in self.known:
            return self.known[espn_id]
        pid, how = self.by_team(name, team, roles)
        if pid is None and how is None:
            pid = self.unique(name, roles)
        if pid is not None and espn_id:
            self.known[espn_id] = pid
        return pid


MAPPER = None


def mapper():
    global MAPPER
    if MAPPER is None:
        MAPPER = Mapper()
    return MAPPER


def person(a, team, role):
    """{id, player_id, name} for an ESPN athlete object; role 'bat' | 'pit'."""
    espn_id = str(a['id']) if a.get('id') else None
    name = a.get('displayName') or a.get('fullName') or a.get('shortName')
    return {'id': espn_id, 'player_id': mapper().lookup(espn_id, name, team, {role}), 'name': name}


def people_in(game):
    """Every {id, player_id, name} record of a game with its (team, role); role None = no evidence of one."""
    for side in ('away', 'home'):
        team = game[side]['team']
        for r in game['box'][side]['batting']:
            yield r, team, 'bat' if r.get('pos') != 'P' else None
        for r in game['box'][side]['pitching']:
            yield r, team, 'pit'
    d = game.get('decisions') or {}
    for r in [d.get('W'), d.get('L'), d.get('S'), *d.get('H', []), *d.get('BS', [])]:
        if r:
            yield r, None, None


def stored_day_files():
    return sorted(glob.glob(os.path.join(OUT_DIR, 'day_*.json')))


def remap(season, reset=False):
    """One player_id per ESPN id across the season's stored days: what rows already carry (unless reset), else
    name + each team the athlete played for (latest first), else a unique name. Rewrites only changed files and
    keeps their fetched_at. -> {espn id: (name, how, rows per section)}."""
    m = mapper()
    files = [(p, d) for p in stored_day_files() for d in [load_json(p)] if d and d.get('season') == season]
    seen = {}
    for _, d in files:
        for g in d['games']:
            for r, team, role in people_in(g):
                if not r.get('id'):
                    continue
                s = seen.setdefault(r['id'], {'name': r['name'], 'teams': [], 'roles': Counter(), 'stored': None})
                if team:
                    if team in s['teams']:
                        s['teams'].remove(team)
                    s['teams'].append(team)  # latest last
                if role:
                    s['roles'][role] += 1
                if r.get('player_id') is not None and not reset:
                    s['stored'] = r['player_id']
    result = {}
    for espn_id, s in seen.items():
        roles = set(s['roles']) or {'bat', 'pit'}
        pid, how = s['stored'], 'stored'
        if pid is None:
            # the athlete's main role first (a position player who pitched is still found as a hitter)
            main = {s['roles'].most_common(1)[0][0]} if s['roles'] else roles
            for try_roles in (main, roles):
                how = None
                for i, team in enumerate(reversed(s['teams'])):
                    pid, how = m.by_team(s['name'], team, try_roles)
                    if how:
                        break
                if how is None:
                    pid = m.unique(s['name'], try_roles)
                    how = 'name_unique' if pid is not None else None
                if how:
                    break
        result[espn_id] = {'pid': pid, 'name': s['name'], 'how': how or 'unmatched', 'team': (s['teams'] or [None])[-1]}
    owners = {}
    for espn_id, r in result.items():
        if r['pid'] is not None:
            owners.setdefault(r['pid'], []).append(espn_id)
    for pid, ids in owners.items():
        if len(ids) > 1:  # two ESPN athletes on one of our players: keep only an answer whose own team agrees
            team = (m.by_id.get(pid) or {}).get('team_abbr')
            keep = [i for i in ids if result[i]['team'] == team]
            for i in ids:
                if len(keep) != 1 or i != keep[0]:
                    result[i].update(pid=None, how='shared_name')
            warnings_seen[f'two ESPN athletes matched player {pid}: {[result[i]["name"] for i in ids]}'] += 1
    m.known = {i: r['pid'] for i, r in result.items() if r['pid'] is not None}
    changed = 0
    for path, d in files:
        dirty = False
        for g in d['games']:
            for r, _, _ in people_in(g):
                pid = result[r['id']]['pid'] if r.get('id') else None
                if r.get('player_id') != pid:
                    r['player_id'], dirty = pid, True
        if dirty:
            write_json(path, d, one_line_rows=True)
            changed += 1
    if changed:
        print(f'player ids: {changed} day files updated')
    return result


def report_mapping(season, result):
    if not result:
        return
    rows, hit, missing = Counter(), Counter(), Counter()
    for path in stored_day_files():
        d = load_json(path)
        if not d or d.get('season') != season:
            continue
        for g in d['games']:
            for side in ('away', 'home'):
                for section in ('batting', 'pitching'):
                    for r in g['box'][side][section]:
                        rows[section] += 1
                        if r.get('player_id') is not None:
                            hit[section] += 1
                        else:
                            missing[(r['name'], g[side]['team'])] += 1
    for section in ('batting', 'pitching'):
        if rows[section]:
            print(f'players, {section}: {hit[section]}/{rows[section]} rows linked ({100 * hit[section] / rows[section]:.1f}%)')
    linked = sum(1 for r in result.values() if r['pid'] is not None)
    print(f'players: {linked}/{len(result)} ESPN athletes linked; how: {dict(Counter(r["how"] for r in result.values()))}')
    if missing:
        print('  most frequent unmatched (name, team, rows):')
        for (n, t), k in missing.most_common(20):
            print(f'    {n} ({t}) x{k}')


# ---------------------------------------------------------------- games

def extra_bases(summary):
    """{(ESPN batter id, '2B' | '3B'): count} from the plays."""
    out, seen = Counter(), set()
    for p in summary.get('plays') or []:
        # G2B = ground-rule double, B2B / B3B = bunt; a few hits are filed as "reached on error" with the text only
        text = p.get('text') or ''
        abbr = (p.get('alternativeType') or {}).get('abbreviation')
        kind = {'2B': '2B', 'G2B': '2B', 'B2B': '2B', '3B': '3B', 'B3B': '3B'}.get(abbr)
        if abbr == 'BER':  # not "doubled off first", which is a double play
            kind = '2B' if ' doubled to ' in text else '3B' if ' tripled to ' in text else None
        if (p.get('type') or {}).get('type') != 'play-result' or not kind:
            continue
        batter = next((x for x in p.get('participants') or [] if x.get('type') == 'batter'), None)
        key = (p.get('atBatId') or p.get('id'))
        if batter and key not in seen:
            seen.add(key)
            out[(str(batter['athlete']['id']), kind)] += 1
    return out


def parse_box(summary, game, team_stats):
    """boxscore.players -> {home, away: {batting[], pitching[]}} or None when ESPN has none."""
    home = game['home']['team']
    extra = extra_bases(summary)
    box, decisions = {}, []
    for t in (summary.get('boxscore') or {}).get('players') or []:
        team = code(t['team']['abbreviation'])
        side = 'home' if team == home else 'away'
        out = {'batting': [], 'pitching': []}
        for block in t.get('statistics') or []:
            kind = block.get('type') or block.get('name')
            if kind not in out:
                continue
            labels = block.get('labels') or []
            expected = ESPN_BATTING if kind == 'batting' else PITCHING
            if block.get('athletes') and labels != expected:
                raise ValueError(f'unexpected {kind} columns {labels}')
            for row in block.get('athletes') or []:
                a = row.get('athlete') or {}
                stats = row.get('stats') or []
                if stats and len(stats) != len(expected):
                    raise ValueError(f'{a.get("displayName")}: {len(stats)} stats for {len(expected)} columns')
                p = person(a, team, 'bat' if kind == 'batting' else 'pit')
                notes = [n.get('text') for n in row.get('notes') or [] if n.get('type') == 'pitchingDecision']
                if kind == 'batting':
                    out[kind].append({'order': row.get('batOrder') or None, 'sub': not row.get('starter'),
                                      'pos': (row.get('position') or {}).get('abbreviation'), **p, 'stats': stats})
                else:
                    out[kind].append({**p, 'stats': stats, 'decision': ', '.join(n for n in notes if n) or None})
                    decisions.extend((p, n) for n in notes if n)
        box[side] = out
    if sorted(box) != ['away', 'home'] or not all(v['batting'] and v['pitching'] for v in box.values()):
        return None, decisions
    for side, sides_box in box.items():
        for stat, name in (('2B', 'doubles'), ('3B', 'triples')):
            counts = [extra.get((r['id'], stat), 0) for r in sides_box['batting']]
            total = ((team_stats.get(side) or {}).get('batting') or {}).get(name)
            ok = total is not None and str(sum(counts)) == str(total)
            if not ok:
                warnings_seen[f'{stat} from the plays disagrees with the team total (left blank)'] += 1
                print(f'  WARN: game {game["id"]} {game[side]["team"]}: {sum(counts)} {name} in the plays, team total {total}')
            for r, n in zip(sides_box['batting'], counts):
                if r['stats']:
                    r['stats'] = r['stats'] + [str(n) if ok else '']
    return {'home': box['home'], 'away': box['away']}, decisions


def decisions_of(found, comp, teams):
    """{W, L, S, H[], BS[]} from the box score's pitching notes ("W, 2-0"; "B, 2" is a blown save), with the
    scoreboard's featured winner / loser / saver as the fallback."""
    out = {}
    for p, text in found:
        letter, _, record = text.partition(',')
        key = {'B': 'BS', 'BS': 'BS'}.get(letter.strip(), letter.strip())
        entry = {**p, 'record': record.strip() or None}
        if key in ('W', 'L', 'S'):
            out[key] = entry
        elif key in ('H', 'BS'):
            out.setdefault(key, []).append(entry)
    for f in comp['status'].get('featuredAthletes') or []:
        key = {'winningPitcher': 'W', 'losingPitcher': 'L', 'savingPitcher': 'S'}.get(f.get('name'))
        if key and key not in out and f.get('athlete'):
            team = next((teams[s] for s in teams if str(teams[s]['id']) == str((f.get('team') or {}).get('id'))), None)
            out[key] = {**person(f['athlete'], team, 'pit'), 'record': f['athlete'].get('record')}
    return out


def linescore_of(header_comp, scoreboard_comp):
    """{away, home: {innings[], R, H, E}}; an unplayed bottom inning is null."""
    out = {}
    head = sides(header_comp)
    board = sides(scoreboard_comp)
    for side in ('away', 'home'):
        h, b = head[side], board[side]
        lines = h.get('linescores') or b.get('linescores') or []
        innings = [int(float(x.get('displayValue', x.get('value')))) for x in lines]

        def num(name):
            v = h.get(name, b.get(name))
            return None if v is None else int(v)

        out[side] = {'innings': innings, 'R': int(b['score']), 'H': num('hits'), 'E': num('errors')}
    width = max(len(out['away']['innings']), len(out['home']['innings']))
    for side in out:
        out[side]['innings'] += [None] * (width - len(out[side]['innings']))
    return out


def scoring_of(summary, team_by_id):
    """One row per change of the score. ESPN lists a run once per related event (a pickoff error: three "plays"), so
    plays with the same running score are one; the play-result's text wins."""
    by_score = {}
    for p in summary.get('plays') or []:
        if not p.get('scoringPlay'):
            continue
        key = (p.get('awayScore'), p.get('homeScore'))
        kind = (p.get('type') or {}).get('type')
        if key in by_score and not (kind == 'play-result' and by_score[key][0] != 'play-result'):
            continue
        period = p.get('period') or {}
        row = {'inning': period.get('number'), 'half': (period.get('type') or '').lower() or None,
               'team': team_by_id.get(str((p.get('team') or {}).get('id'))), 'text': p.get('text'),
               'away': p.get('awayScore'), 'home': p.get('homeScore')}
        by_score[key] = (kind, row)
    return sorted((r for _, r in by_score.values()), key=lambda r: (r['away'] + r['home'], r['inning']))


def parse_game(ev, summary):
    """-> (box labels or None, game). Raises when the summary is unusable."""
    comp = ev['competitions'][0]
    teams = sides(comp)
    status = comp['status']['type'].get('detail') or 'Final'
    extra = re.match(r'^Final/(\d+)$', status)
    stage, league = stage_of(ev)
    out = {'id': ev['id'], 'start': ev['date'], 'status': status, 'innings': int(extra.group(1)) if extra else 9,
           'stage': stage, 'league': league, 'note': note_of(comp), 'neutral': bool(comp.get('neutralSite')),
           'venue': (comp.get('venue') or {}).get('fullName')}
    if stage != 'regular':
        out['series'] = (comp.get('series') or {}).get('summary')
    by_side = {}
    for side in ('home', 'away'):
        c = teams[side]
        record = next((r.get('summary') for r in c.get('records') or [] if r.get('type') in ('total', 'ytd')), None)
        out[side] = {'team': code(c['team']['abbreviation']), 'name': c['team'].get('displayName'),
                     'score': int(c['score']), 'winner': bool(c.get('winner')), 'record': record}
        by_side[side] = {'id': c['team']['id'], 'team': out[side]['team']}
    team_by_id = {str(v['id']): v['team'] for v in by_side.values()}
    out['linescore'] = linescore_of(summary['header']['competitions'][0], comp)
    stats = {}
    for t in summary['boxscore']['teams']:
        side = 'home' if code(t['team']['abbreviation']) == out['home']['team'] else 'away'
        blocks = {b.get('name'): {s['name']: s.get('displayValue') for s in b.get('stats') or []}
                  for b in t.get('statistics') or []}
        stats[side] = {name: {k: blocks[name][k] for k in keys if k in blocks[name]}
                       for name, keys in TEAM_STATS.items() if name in blocks}
    if not (stats.get('home') and stats.get('away')):
        raise ValueError(f'game {ev["id"]}: no team stats')
    out['team_stats'] = {'home': stats['home'], 'away': stats['away']}
    out['box'], found = parse_box(summary, out, stats)
    out['decisions'] = decisions_of(found, comp, {s: by_side[s] for s in by_side})
    out['scoring'] = scoring_of(summary, team_by_id)
    out['highlights'] = espn.highlights(summary, comp)
    return (BOX_LABELS if out['box'] else None), out


class MLB(espn.DaySport):
    out_dir = OUT_DIR
    time_key = 'start'
    empty_labels = BOX_LABELS
    max_age_days = 10  # a finished day is only re-fetched for ten days (ESPN's stat corrections); partial days always
    deadline = None

    def get_json(self, path):
        return get_json(path)

    def first_date(self, season):
        return date(season, 3, 1)

    def season_label(self, season):
        return str(season)

    def keep_going(self):
        if self.deadline and time.time() > self.deadline:
            print('STOPPED: the time limit was reached; run again with --backfill to continue')
            self.deadline = None
            self.stopped = True
            return False
        return not getattr(self, 'stopped', False)

    def state_of(self, ev):
        if ev['competitions'][0]['status']['type'].get('name') == 'STATUS_SUSPENDED':
            warnings_seen[f'suspended game {ev["id"]} on {espn.us_day(ev["date"])} (listed like a postponement)'] += 1
            return 'postponed'
        return espn.state_of(ev)

    def shown(self, ev):
        if (ev.get('season') or {}).get('type') not in SEASON_TYPES:
            return False
        comp = ev['competitions'][0]
        codes = [code(c['team'].get('abbreviation')) for c in comp['competitors']]
        bad = [c for c in codes if c not in TEAMS]
        if bad:
            unknown_codes.update(bad)
            return False
        if self.state_of(ev) == 'pending' and ev['season']['type'] == 3:
            seen_pending[ev['id']] = ev
        return True

    def unplayed_fields(self, ev):
        stage, league = stage_of(ev)
        comp = ev['competitions'][0]
        return {'stage': stage, 'league': league, 'note': note_of(comp),
                'status': comp['status']['type'].get('description')}

    def team(self, competitor):
        return code(competitor['team']['abbreviation'])

    def parse_game(self, ev, summary):
        return parse_game(ev, summary)

    def box_rows(self, game):
        return sum(len(rows) for s in ('home', 'away') for rows in game['box'][s].values())

    def check_game(self, game, labels):
        ri = labels['batting'].index('R')
        for side in ('home', 'away'):
            t = game[side]
            line = game['linescore'][side]
            if sum(x or 0 for x in line['innings']) != t['score']:
                warnings_seen['linescore does not add up to the score'] += 1
                print(f'  WARN: game {game["id"]} {t["team"]}: linescore {line["innings"]} vs {t["score"]}')
            runs = sum(int(r['stats'][ri]) for r in game['box'][side]['batting']
                       if r['stats'] and r['stats'][ri].isdigit())
            if runs != t['score']:
                warnings_seen['box score runs do not add up to the score'] += 1
                print(f'  WARN: game {game["id"]} {t["team"]}: box runs {runs} vs {t["score"]}')
        last = game['scoring'][-1] if game['scoring'] else {'away': 0, 'home': 0}
        if (last['away'], last['home']) != (game['away']['score'], game['home']['score']):
            warnings_seen['scoring plays do not reach the final score'] += 1
            print(f'  WARN: game {game["id"]}: scoring ends {last["away"]}-{last["home"]}, '
                  f'final {game["away"]["score"]}-{game["home"]["score"]}')


SPORT = MLB()


# ---------------------------------------------------------------- season

def stored_finals(season):
    days = espn.stored_days(SPORT, season)
    return [g for d in sorted(days) for g in days[d]['games']]


def check_records(finals):
    """ESPN's record on each regular-season game against our own count through that game. Postseason games carry the
    final regular-season record. -> number of team records that differ."""
    tally, bad, checked = {}, [], 0
    for g in sorted(finals, key=lambda g: (g['start'], g['id'])):
        for side in ('away', 'home'):
            t = g[side]
            w, l = tally.get(t['team'], (0, 0))
            if g['stage'] == 'regular':
                w, l = (w + 1, l) if t['winner'] else (w, l + 1)
                tally[t['team']] = (w, l)
            checked += 1
            if t['record'] != f'{w}-{l}':
                bad.append(f'{g["id"]} {g["start"][:10]} {t["team"]} {g["stage"]}: ESPN {t["record"]}, counted {w}-{l}')
    print(f'records: {checked - len(bad)}/{checked} team records equal our count of the stored finals through that game')
    for line in bad[:30]:
        print(f'  differs: {line}')
    return len(bad)


def parse_standings(data, season):
    rows = []
    for league in data['children']:
        for div in league['children']:
            table = div['standings']
            if table.get('season') != season or table.get('seasonType') != 2:
                raise ValueError(f'standings are for season {table.get("season")} type {table.get("seasonType")}')
            for e in table['entries']:
                st = {x['name']: x for x in e['stats']}

                def num(name):
                    return int(round(float(st[name]['value'])))

                def text(name):
                    x = st.get(name) or {}
                    return x.get('summary') or x.get('displayValue')

                w, l = num('wins'), num('losses')
                rows.append({'team': code(e['team']['abbreviation']), 'name': e['team'].get('displayName'),
                             'league': league['abbreviation'], 'division': div['name'],
                             'gp': w + l, 'wins': w, 'losses': l, 'pct': round(w / (w + l), 3) if w + l else 0.0,
                             'gb': None, 'home': text('Home'), 'road': text('Road'),
                             'rs': num('pointsFor'), 'ra': num('pointsAgainst'),
                             'diff': num('pointsFor') - num('pointsAgainst'),
                             'streak': text('streak'), 'l10': text('Last Ten Games'), 'clincher': text('clincher'),
                             'div_rank': None})
    teams = {r['team'] for r in rows}
    divisions = [r['division'] for r in rows]
    if len(rows) != 30 or teams != TEAMS:
        raise ValueError(f'expected the 30 known teams, got {len(rows)} (unknown: {sorted(teams - TEAMS)})')
    if len(set(divisions)) != 6 or any(divisions.count(d) != 5 for d in set(divisions)):
        raise ValueError('expected 6 divisions of 5')
    if sorted({r['league'] for r in rows}) != ['AL', 'NL']:
        raise ValueError('expected AL and NL')
    if sum(r['wins'] for r in rows) != sum(r['losses'] for r in rows):
        raise ValueError('wins do not balance losses')
    if not any(r['wins'] for r in rows):
        raise ValueError('no games played yet')
    out = []
    for div in sorted(set(divisions), key=lambda d: (d.split()[0], ['East', 'Central', 'West'].index(d.split()[-1]))):
        table = sorted((r for r in rows if r['division'] == div), key=lambda r: (-r['pct'], -r['wins'], -r['diff'], r['team']))
        lead = table[0]
        for i, r in enumerate(table):
            r['gb'] = ((lead['wins'] - r['wins']) + (r['losses'] - lead['losses'])) / 2
            r['div_rank'] = i + 1
        out += table
    return out


def game_winner(g):
    return next((g[s]['team'] for s in ('home', 'away') if g[s]['winner']), None)


def postseason_block(finals, pending):
    """rounds[] {stage, label, matches[], series[]} from the stored games (+ unplayed ones ESPN lists)."""
    rounds = []
    for stage in STAGE_ORDER[1:]:
        games = sorted((g for g in finals if g.get('stage') == stage), key=lambda g: (g['start'], g['id']))
        matches = [{'id': g['id'], 'date': espn.us_day(g['start']), 'start': g['start'], 'league': g.get('league'),
                    'home': g['home']['team'], 'away': g['away']['team'], 'state': 'final', 'hs': g['home']['score'],
                    'as': g['away']['score'], 'innings': g['innings'], 'note': g.get('note')} for g in games]
        done = {g['id'] for g in games}
        for ev in pending:
            st, league = stage_of(ev)
            if st == stage and ev['id'] not in done:
                t = sides(ev['competitions'][0])
                matches.append({'id': ev['id'], 'date': espn.us_day(ev['date']), 'start': ev['date'], 'league': league,
                                'home': SPORT.team(t['home']), 'away': SPORT.team(t['away']), 'state': 'pending',
                                'note': note_of(ev['competitions'][0])})
        if not matches:
            continue
        groups = {}
        for g in games:
            groups.setdefault((g.get('league'), frozenset((g['home']['team'], g['away']['team']))), []).append(g)
        series = []
        for (league, teams), own in sorted(groups.items(), key=lambda kv: (kv[0][0] or '', sorted(kv[0][1]))):
            wins, after = {t: 0 for t in sorted(teams)}, []
            for g in own:
                w = game_winner(g)
                if w:
                    wins[w] += 1
                after.append(dict(wins))
            winner = next((t for t, n in wins.items() if n >= WINS_NEEDED[stage]), None)
            series.append({'league': league, 'teams': sorted(teams), 'games': [g['id'] for g in own], 'wins': wins,
                           'winner': winner, 'after': after})
        rounds.append({'stage': stage, 'label': STAGE_LABEL[stage],
                       'matches': sorted(matches, key=lambda m: (m['start'], m['id'])), 'series': series})
    return {'rounds': rounds}


SERIES_RE = re.compile(r'^(?P<t>[A-Z]+) (?:leads?|wins?) series (?P<a>\d)-(?P<b>\d)$')


def check_series(block, finals):
    """Each built series against ESPN's "Game N" note and its series line on every game."""
    by_id = {g['id']: g for g in finals}
    built = notes = lines = bad = 0
    for rnd in block['rounds']:
        for s in rnd['series']:
            built += 1
            for i, gid in enumerate(s['games']):
                g = by_id[gid]
                m = re.search(r'Game (\d+)', g.get('note') or '')
                if m:
                    notes += 1
                    if int(m.group(1)) != i + 1:
                        bad += 1
                        print(f'  WARN: series {"-".join(s["teams"])}: game {gid} is "{g["note"]}" but number {i + 1} stored')
                text = (g.get('series') or '').strip()
                tally = sorted(s['after'][i].values(), reverse=True)
                m = SERIES_RE.match(text)
                if m:
                    ok = [int(m['a']), int(m['b'])] == tally and s['after'][i].get(code(m['t'])) == tally[0]
                elif text.startswith('Series tied'):
                    ok = text == f'Series tied {tally[0]}-{tally[1]}' and tally[0] == tally[1]
                else:
                    continue
                lines += 1
                if not ok:
                    bad += 1
                    print(f'  WARN: series {"-".join(s["teams"])}: ESPN "{text}" on {gid} but the stored games say {s["after"][i]}')
    print(f'series: {built} built, {notes} game numbers and {lines} ESPN series lines compared, {bad} disagree')
    return bad


def espn_leaders(season):
    """ESPN's leader lists, only when the season it answers with is this one (regular season)."""
    data = None
    for attempt in range(RETRIES + 1):
        try:
            data = get_json(LEADERS_URL)
            break
        except (requests.RequestException, ValueError) as ex:
            print(f'  leaders try {attempt + 1}: {type(ex).__name__}')
    if data is None:
        raise ValueError('leaders did not answer')
    req = data.get('requestedSeason') or {}
    if req.get('year') != season or (req.get('type') or {}).get('type') != 2:
        raise ValueError(f'leaders are for season {req.get("year")} type {(req.get("type") or {}).get("type")}')
    cats = {c['name']: c for c in data['leaders']['categories']}
    out = {}
    for espn_name, key, label in LEADER_CATS:
        cat = cats.get(espn_name) or {}
        rows = []
        for e in (cat.get('leaders') or [])[:TOP_N]:  # ESPN's order (lower is better for ERA and WHIP)
            a = e['athlete']
            team = code((e.get('team') or {}).get('abbreviation'))
            pos = (a.get('position') or {}).get('abbreviation')
            value = float(e['value'])
            rank = rows[-1]['rank'] if rows and rows[-1]['value'] == value else len(rows) + 1
            p = person(a, team, 'pit' if pos in ('SP', 'RP', 'CL', 'P') else 'bat')
            rows.append({'rank': rank, **p, 'team': team, 'pos': pos, 'value': value})
        if rows:
            out[key] = {'label': label, 'abbr': cat.get('abbreviation'), 'rows': rows}
    if len(out) != len(LEADER_CATS):
        raise ValueError(f'only {len(out)} of {len(LEADER_CATS)} leader categories')
    return out


def computed_leaders(finals):
    """Counting leaders from our own regular-season box scores (no rate stats)."""
    totals, info = {k: Counter() for k in ('h', 'hr', 'rbi', 'w', 'sv', 'k')}, {}
    for g in finals:
        if g['stage'] != 'regular':
            continue
        for side in ('away', 'home'):
            for section, pairs in (('batting', (('h', 'H'), ('hr', 'HR'), ('rbi', 'RBI'))), ('pitching', (('k', 'K'),))):
                for r in g['box'][side][section]:
                    if not r['stats']:
                        continue
                    info[r['id']] = (r, g[side]['team'])
                    for key, label in pairs:
                        v = r['stats'][BOX_LABELS[section].index(label)]
                        totals[key][r['id']] += int(v) if v.isdigit() else 0
        for key, letter in (('w', 'W'), ('sv', 'S')):
            p = (g.get('decisions') or {}).get(letter)
            if p:
                totals[key][p['id']] += 1
    labels = {k: label for _, k, label in LEADER_CATS}
    out = {}
    for key, counts in totals.items():
        rows = []
        for espn_id, value in sorted(counts.items(), key=lambda kv: (-kv[1], info.get(kv[0], ({'name': ''},))[0]['name'])):
            if len(rows) == TOP_N or value <= 0:
                break
            if espn_id not in info:
                continue
            r, team = info[espn_id]
            rank = rows[-1]['rank'] if rows and rows[-1]['value'] == value else len(rows) + 1
            rows.append({'rank': rank, 'id': espn_id, 'player_id': r['player_id'], 'name': r['name'], 'team': team,
                         'pos': r.get('pos'), 'value': value})
        if rows:
            out[key] = {'label': labels[key], 'abbr': key.upper(), 'rows': rows}
    if not out:
        raise ValueError('nothing to compute')
    return out


def update_season(season):
    """Standings, postseason and leaders each keep their old content when their fetch fails. Nothing is written
    before the season has a stored final; the file is rewritten only when content changes."""
    finals = stored_finals(season)
    if not finals:
        print(f'season file: no stored finals for {season} yet')
        return
    path = os.path.join(OUT_DIR, f'season_{season}.json')
    old = load_json(path) or {}
    new = espn.without_stamp(old)
    new.update(season=season, label=str(season))
    today = utc_now('%Y-%m-%d')
    check_records(finals)
    try:
        rows = parse_standings(get_json(STANDINGS_URL.format(season=season)), season)
        if rows != old.get('standings'):
            new.update(standings=rows, standings_updated=today)
        print(f'standings: {len(rows)} teams')
    except Exception as ex:
        print(f'GUARD: standings: {type(ex).__name__}: {ex}; keeping the old standings')
    try:
        block = postseason_block(finals, [ev for ev in seen_pending.values() if ev.get('season', {}).get('year') == season])
        had = {m['id'] for r in (old.get('postseason') or {}).get('rounds', []) for m in r['matches'] if m['state'] == 'final'}
        lost = had - {m['id'] for r in block['rounds'] for m in r['matches']}
        if lost:
            print(f'GUARD: postseason: {len(lost)} stored final games missing; keeping the old postseason block')
        elif block['rounds']:
            new['postseason'] = block
            check_series(block, finals)
    except Exception as ex:
        print(f'GUARD: postseason: {type(ex).__name__}: {ex}; keeping the old postseason')
    try:
        try:
            found, source = espn_leaders(season), 'espn'
        except Exception as ex:
            print(f'GUARD: ESPN leaders: {type(ex).__name__}: {ex}')
            if old.get('leaders_source') == 'espn':
                raise
            found, source = computed_leaders(finals), 'computed'
        if found != old.get('leaders') or source != old.get('leaders_source'):
            new.update(leaders=found, leaders_source=source, leaders_updated=today)
        print(f'leaders: {len(found)} categories ({source})')
    except Exception as ex:
        print(f'GUARD: leaders: {type(ex).__name__}: {ex}; keeping the old leaders')
    if not (new.get('standings') or new.get('leaders') or new.get('postseason')):
        return
    if not write_if_changed(path, new, old, one_line_rows=True):
        print('season file: unchanged')
        return
    print(f'season file: wrote {os.path.basename(path)}')


def main():
    ap = argparse.ArgumentParser(description='Refresh MLB ReView data.')
    ap.add_argument('--refetch-all', action='store_true', help='re-fetch every game day of the season')
    ap.add_argument('--season', type=int, help='default: the season ESPN calls current')
    ap.add_argument('--backfill', action='store_true', help='look at every month, skip days already stored')
    ap.add_argument('--max-minutes', type=float, help='stop before a new day after this long')
    ap.add_argument('--remap', action='store_true', help='recompute every player_id from the master')
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    started = time.time()
    m = mapper()
    if m.size < 900:
        print('GUARD: mlb_players_master.json missing or too small; keeping existing review files')
        return
    try:
        season = args.season or int(get_json('scoreboard')['season']['year'])
        for path in stored_day_files():  # ids already decided stay decided, so a re-fetch changes nothing
            d = load_json(path)
            if d and d.get('season') == season and not args.remap:
                for g in d['games']:
                    for r, _, _ in people_in(g):
                        if r.get('id') and r.get('player_id') is not None:
                            m.known[r['id']] = r['player_id']
        if args.max_minutes:
            SPORT.deadline = started + args.max_minutes * 60
        try:
            espn.update_days(SPORT, season, args.refetch_all, all_months=args.backfill)
        except Exception as ex:
            print(f'GUARD: days: {type(ex).__name__}: {ex}; keeping existing files')
        try:
            result = remap(season, args.remap)
            if not getattr(SPORT, 'stopped', False):
                update_season(season)
                report_mapping(season, result)
        except Exception as ex:
            print(f'GUARD: season: {type(ex).__name__}: {ex}; keeping existing files')
    except StopRun as ex:
        print(f'STOPPED: {ex}; the days already written are complete. Run again later with --backfill.')
    except Exception as ex:
        print(f'GUARD: {type(ex).__name__}: {ex}; keeping existing review files')
    if unknown_codes:
        print(f'dropped (not one of our 30 teams): {dict(unknown_codes)}')
    for text, n in sorted(warnings_seen.items()):
        print(f'warning x{n}: {text}')
    print(f'requests: {REQUESTS["sent"]} sent, {REQUESTS["failed"]} failed; {(time.time() - started) / 60:.1f} min')


if __name__ == '__main__':
    main()
    sys.exit(0)
