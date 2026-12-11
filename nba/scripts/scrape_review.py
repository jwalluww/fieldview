"""
ReView (NBA): daily "what happened" data + season-to-date data from ESPN's public site API.

Writes into nba/data/review/:
  day_<YYYY-MM-DD>.json  one per US game day with at least one final game (or, once the date has passed,
                         nothing but postponed games). A day with games still to play carries
                         partial: true, games_remaining and pending[] (matchups only). Postponed games are
                         settled: listed in postponed[] with no score or box; the makeup game appears on
                         its own date under its new ESPN id.
  index.json             {season, label, latest_day (last complete with a final), current_day (last with
                         any final), next_day, days{date: {final, pending, postponed}}, last_changed}
  season_<season>.json   standings (30 teams), playoff picture and stat leaders.
Games are found by month (?dates=YYYYMM&limit=1000; ESPN rejects date ranges): the current and previous
month on a normal run, every month since October when nothing is stored yet or with --refetch-all.
The latest 2 complete days and any partial day are re-fetched each run (stat corrections); older days are
never re-fetched unless --refetch-all is given.
Any failure keeps the old files (exit 0): each day, the standings and each leader category fail
independently.

Kept: regular season (stage regular, cup_group, cup_knockout, cup_final; the Cup final does not count in
the standings), play-in, playoffs. Dropped: preseason, All-Star and any game with a team outside the 30
(London Lions, STARS / STRIPES / WORLD, TBD placeholders).
Player ids are ESPN athlete ids, which are our NBA player_id. Records are the scoreboard's, which ESPN
serves as of each game.
Day discovery, partial / postponed days, the keep-old guards and index.json are shared with the NHL
(shared/scripts/espn_review.py, DaySport); this file holds what is NBA-specific.

Usage: python nba/scripts/scrape_review.py [--refetch-all]
"""
import argparse, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shared', 'scripts'))
import espn_review as espn
from espn_review import load_json, sides, utc_now, write_if_changed

OUT_DIR = os.path.join(ROOT, 'nba', 'data', 'review')
BASE = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/'
STANDINGS_URL = ('https://site.api.espn.com/apis/v2/sports/basketball/nba/standings'
                 '?level=3&season={season}&seasontype=2')
LEADERS_URL = ('https://site.api.espn.com/apis/site/v3/sports/basketball/nba/leaders'
               '?season={season}&seasontype=2')
TIMEOUT, RETRIES = 40, 2  # month and leader documents are several MB; the leaders endpoint is flaky
# ESPN abbreviation -> ours (everything else is identical)
TEAM_MAP = {'GS': 'GSW', 'NO': 'NOP', 'NY': 'NYK', 'SA': 'SAS', 'UTAH': 'UTA', 'WSH': 'WAS'}
TEAMS = set('ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL MIN NOP NYK OKC ORL PHI '
            'PHX POR SAC SAS TOR UTA WAS'.split())
SEASON_TYPES = {2, 3, 5}  # regular, playoffs, play-in (1 = preseason)
TEAM_STAT_KEYS = ['fieldGoalsMade-fieldGoalsAttempted', 'fieldGoalPct',
                  'threePointFieldGoalsMade-threePointFieldGoalsAttempted', 'threePointFieldGoalPct',
                  'freeThrowsMade-freeThrowsAttempted', 'freeThrowPct', 'totalRebounds', 'offensiveRebounds',
                  'assists', 'totalTurnovers', 'pointsInPaint', 'fastBreakPoints', 'largestLead']
NEEDED_LABELS = {'MIN', 'PTS', 'FG', '3PT', 'FT', 'REB', 'AST', 'TO', 'STL', 'BLK'}  # what the page reads
LEADER_CATS = [('pts', 'pointsPerGame'), ('reb', 'reboundsPerGame'), ('ast', 'assistsPerGame'),
               ('stl', 'stealsPerGame'), ('blk', 'blocksPerGame'), ('tpm', '3PointsMadePerGame'),
               ('fg_pct', 'fieldGoalPercentage'), ('tp_pct', '3PointPct'), ('ft_pct', 'FreeThrowPct')]
TOP_N = 10
PLAYOFF_SEEDS = 6
PLAYIN_SEEDS = 4  # 7-10


def get_json(path):
    url = path if path.startswith('https://') else BASE + path
    return espn.get_json(url, timeout=TIMEOUT, retries=RETRIES)


def code(abbr):
    return TEAM_MAP.get(abbr, abbr)


# ---------------------------------------------------------------- games

def note_of(comp):
    return next((n['headline'] for n in comp.get('notes') or [] if n.get('headline')), None)


def stage_of(ev):
    """The game's stage, or None when ReView does not show it (preseason, All-Star, unknown teams)."""
    comp = ev['competitions'][0]
    kind = (comp.get('type') or {}).get('abbreviation')
    season_type = (ev.get('season') or {}).get('type')
    if season_type not in SEASON_TYPES or kind == 'ALLSTAR':
        return None
    if any(code(c['team'].get('abbreviation')) not in TEAMS for c in comp['competitors']):
        return None
    if season_type == 3:
        return 'playoffs'
    if season_type == 5:
        return 'playin'
    note = note_of(comp) or ''
    if kind == 'CC' or 'NBA Cup Championship' in note:
        return 'cup_final'
    if 'NBA Cup' in note:
        return 'cup_group' if 'Group' in note else 'cup_knockout'
    return 'regular'


def parse_box(summary, home_code):
    """boxscore.players -> (labels, {home: rows, away: rows}). A row is {id, name, pos, starter, stats} or,
    for a player who did not play, {id, name, pos, dnp: reason}. (None, None) when ESPN has no box score."""
    labels, box = None, {}
    for t in (summary.get('boxscore') or {}).get('players') or []:
        block = (t.get('statistics') or [{}])[0]
        athletes = block.get('athletes') or []
        if not athletes:
            continue
        got = block.get('labels') or []
        if not NEEDED_LABELS <= set(got) or (labels and got != labels):
            raise ValueError(f'unexpected box score columns {got}')
        labels = got
        rows = []
        for row in athletes:
            a = row.get('athlete') or {}
            # ESPN has rows with no id and only a short name (a DNP with no player page): keep them, unlinked
            out = {'id': str(a['id']) if a.get('id') else None, 'name': a.get('displayName') or a.get('shortName'),
                   'pos': (a.get('position') or {}).get('abbreviation')}
            stats = row.get('stats') or []
            if row.get('didNotPlay') or not stats:
                # ESPN fills 'reason' on players who did play too, so it only means something here
                out['dnp'] = (row.get('reason') or '') if row.get('didNotPlay') else ''
            else:
                if len(stats) != len(labels):
                    raise ValueError(f'{out["name"]}: {len(stats)} stats for {len(labels)} columns')
                out.update(starter=bool(row.get('starter')), stats=stats)
            rows.append(out)
        box['home' if code(t['team']['abbreviation']) == home_code else 'away'] = rows
    if sorted(box) != ['away', 'home'] or not all(any('stats' in r for r in rows) for rows in box.values()):
        return None, None
    return labels, {'home': box['home'], 'away': box['away']}


def parse_game(ev, summary):
    """-> (box labels or None, game). Raises when the summary is unusable."""
    comp = ev['competitions'][0]
    teams = sides(comp)
    out = {'id': ev['id'], 'tip': ev['date'], 'status': comp['status']['type']['detail'], 'stage': stage_of(ev),
           'note': note_of(comp), 'neutral': bool(comp.get('neutralSite')),
           'venue': (comp.get('venue') or {}).get('fullName')}
    for side in ('home', 'away'):
        c = teams[side]
        record = next((r.get('summary') for r in c.get('records') or [] if r.get('type') == 'total'), None)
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
    out['highlights'] = espn.highlights(summary, comp)
    return labels, out


# ---------------------------------------------------------------- days (shared logic in espn_review)

class NBA(espn.DaySport):
    out_dir = OUT_DIR
    first_month = 10

    def get_json(self, path):
        return get_json(path)

    def shown(self, ev):
        return bool(stage_of(ev))

    def unplayed_fields(self, ev):
        return {'stage': stage_of(ev), 'note': note_of(ev['competitions'][0])}

    def team(self, competitor):
        return code(competitor['team']['abbreviation'])

    def parse_game(self, ev, summary):
        return parse_game(ev, summary)

    def check_game(self, game, labels):
        for side in ('home', 'away'):
            i = labels.index('PTS')
            total = sum(int(r['stats'][i]) for r in game['box'][side] if 'stats' in r and r['stats'][i].isdigit())
            if total != game[side]['score']:
                print(f'  WARN: game {game["id"]} {game[side]["team"]}: players scored {total}, final {game[side]["score"]}')


SPORT = NBA()


def season_label(season):
    return SPORT.season_label(season)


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

                def shown(name):
                    x = st.get(name) or {}
                    return x.get('displayValue') or x.get('summary')

                w, l = int(st['wins']['value']), int(st['losses']['value'])
                rows.append({'team': code(e['team']['abbreviation']), 'name': e['team'].get('displayName'),
                             'conference': conf['abbreviation'], 'division': div['name'], 'wins': w, 'losses': l,
                             'pct': round(w / (w + l), 4) if w + l else 0.0, 'gb': None,
                             'streak': shown('streak'), 'l10': shown('Last Ten Games'), 'home': shown('Home'),
                             'road': shown('Road'), 'conf': shown('vs. Conf.'), 'div': shown('vs. Div.'),
                             'ppg': round(float(st['avgPointsFor']['value']), 1),
                             'opp_ppg': round(float(st['avgPointsAgainst']['value']), 1),
                             'diff': round(float(st['differential']['value']), 1),
                             'seed': int(st['playoffSeed']['value']), 'div_rank': None,
                             'clincher': shown('clincher')})
    teams = {r['team'] for r in rows}
    divisions = [r['division'] for r in rows]
    if len(rows) != 30 or teams != TEAMS:
        raise ValueError(f'expected the 30 known teams, got {len(rows)} (unknown: {sorted(teams - TEAMS)})')
    if len(set(divisions)) != 6 or any(divisions.count(d) != 5 for d in set(divisions)):
        raise ValueError('expected 6 divisions of 5')
    if sorted({r['conference'] for r in rows}) != ['East', 'West']:
        raise ValueError('expected East and West')
    if sum(r['wins'] for r in rows) != sum(r['losses'] for r in rows):
        raise ValueError('wins and losses do not balance')
    if not any(r['wins'] for r in rows):
        raise ValueError('no games played yet')
    rows.sort(key=lambda r: (r['conference'], r['seed']))
    ranks = {}
    for r in rows:
        ranks[r['division']] = r['div_rank'] = ranks.get(r['division'], 0) + 1
    for conf in ('East', 'West'):
        table = [r for r in rows if r['conference'] == conf]
        if [r['seed'] for r in table] != list(range(1, 16)):
            raise ValueError(f'{conf} seeds are not 1-15')
        # games behind the conference's best record: ESPN's gamesBehind is per division at this level
        best = max(r['wins'] - r['losses'] for r in table)
        for r in table:
            behind = (best - (r['wins'] - r['losses'])) / 2
            r['gb'] = f'{behind:g}' if behind else '-'
    return rows


def playoff_picture(rows):
    out = {}
    for conf in ('East', 'West'):
        order = [r['team'] for r in rows if r['conference'] == conf]  # already in seed order
        out[conf] = {'playoffs': order[:PLAYOFF_SEEDS], 'playin': order[PLAYOFF_SEEDS:PLAYOFF_SEEDS + PLAYIN_SEEDS]}
    return out


def parse_leaders(data, season):
    req = data['requestedSeason']
    if req.get('year') != season or (req.get('type') or {}).get('type') != 2:
        raise ValueError('leaders are not for this regular season')
    cats = {c['name']: c for c in data['leaders']['categories']}
    out = {}
    for key, name in LEADER_CATS:
        try:
            entries = sorted((cats.get(name) or {}).get('leaders') or [], key=lambda e: -e['value'])[:TOP_N]
            # ESPN serves 3-point percentage as a fraction (0.625) and the other percentages as 0-100
            scale = 100 if key == 'tp_pct' and all(e['value'] <= 1 for e in entries) else 1
            rows = []
            for e in entries:
                a = e['athlete']
                team = code((e.get('team') or {}).get('abbreviation'))
                value = round(float(e['value']) * scale, 3)
                rank = rows[-1]['rank'] if rows and rows[-1]['value'] == value else len(rows) + 1
                rows.append({'rank': rank, 'id': str(a['id']), 'name': a.get('displayName') or a.get('fullName'),
                             'team': team, 'pos': (a.get('position') or {}).get('abbreviation'), 'value': value})
        except (KeyError, TypeError, ValueError) as ex:
            print(f'  WARN: leaders category {key}: {type(ex).__name__}: {ex}; keeping any old rows')
            continue
        if rows:
            out[key] = rows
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
    new.update(season=season, label=season_label(season))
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


def main():
    ap = argparse.ArgumentParser(description='Refresh NBA ReView data.')
    ap.add_argument('--refetch-all', action='store_true', help='re-fetch every game day of the season')
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)
    try:
        season = int(get_json('scoreboard')['season']['year'])
    except Exception as ex:
        print(f'GUARD: {type(ex).__name__}: {ex}; keeping existing review files')
        return
    for name, step in (('days', lambda: espn.update_days(SPORT, season, args.refetch_all)), ('season', lambda: update_season(season))):
        try:
            step()
        except Exception as ex:
            print(f'GUARD: {name}: {type(ex).__name__}: {ex}; keeping existing files')


if __name__ == '__main__':
    main()
    sys.exit(0)
