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

Usage: python nba/scripts/scrape_review.py [--refetch-all]
"""
import argparse, glob, os, sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'shared', 'scripts'))
import espn_review as espn
from espn_review import load_json, utc_now, write_if_changed, write_json

OUT_DIR = os.path.join(ROOT, 'nba', 'data', 'review')
BASE = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/'
STANDINGS_URL = ('https://site.api.espn.com/apis/v2/sports/basketball/nba/standings'
                 '?level=3&season={season}&seasontype=2')
LEADERS_URL = ('https://site.api.espn.com/apis/site/v3/sports/basketball/nba/leaders'
               '?season={season}&seasontype=2')
TIMEOUT, RETRIES = 40, 2  # month and leader documents are several MB; the leaders endpoint is flaky
US_DAY = ZoneInfo('America/New_York')  # ESPN's ?dates= groups games by US Eastern calendar day
REFETCH_LATEST = 2
# ESPN abbreviation -> ours (everything else is identical)
TEAM_MAP = {'GS': 'GSW', 'NO': 'NOP', 'NY': 'NYK', 'SA': 'SAS', 'UTAH': 'UTA', 'WSH': 'WAS'}
TEAMS = set('ATL BOS BKN CHA CHI CLE DAL DEN DET GSW HOU IND LAC LAL MEM MIA MIL MIN NOP NYK OKC ORL PHI '
            'PHX POR SAC SAS TOR UTA WAS'.split())
SEASON_TYPES = {2, 3, 5}  # regular, playoffs, play-in (1 = preseason)
SETTLED_UNPLAYED = {'STATUS_POSTPONED', 'STATUS_CANCELED'}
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


def season_label(season):
    return f'{season - 1}-{season % 100:02d}'


def us_day(iso):
    return datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone(US_DAY).strftime('%Y-%m-%d')


def today_us():
    return datetime.now(US_DAY).date()


# ---------------------------------------------------------------- games

def sides(comp):
    return {c['homeAway']: c for c in comp['competitors']}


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


def state_of(ev):
    status = ev['competitions'][0]['status']['type']
    if status.get('name') in SETTLED_UNPLAYED:
        return 'postponed'
    return 'final' if status.get('completed') else 'pending'


def unplayed(ev, state=False):
    """A pending or postponed game: matchup only (a stored live score would be stale)."""
    comp = ev['competitions'][0]
    teams = sides(comp)
    out = {'id': ev['id'], 'tip': ev['date']}
    if state:
        out['state'] = comp['status']['type'].get('state')
    out.update(stage=stage_of(ev), note=note_of(comp))
    for side in ('home', 'away'):
        out[side] = {'team': code(teams[side]['team']['abbreviation'])}
    return out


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


# ---------------------------------------------------------------- days

def stored_days(season):
    out = {}
    for path in glob.glob(os.path.join(OUT_DIR, 'day_*.json')):
        d = load_json(path)
        if d and d.get('season') == season and d.get('date'):
            out[d['date']] = d
    return out


def next_month(first):
    return (first + timedelta(days=32)).replace(day=1)


def months_between(start, end):
    """'YYYYMM' for every month from start to end (dates), inclusive."""
    m, out = start.replace(day=1), []
    while m <= end:
        out.append(m.strftime('%Y%m'))
        m = next_month(m)
    return out


def fetch_month(month, season, events):
    """Adds the month's shown games of this season to events {id: event}. False when the request fails."""
    try:
        found = get_json(f'scoreboard?dates={month}&limit=1000').get('events') or []
    except Exception as ex:
        print(f'GUARD: month {month}: {type(ex).__name__}: {ex}')
        return False
    kept = 0
    for ev in found:
        try:
            if (ev.get('season') or {}).get('year') == season and stage_of(ev):
                events[ev['id']] = ev
                kept += 1
        except (KeyError, IndexError, TypeError) as ex:
            print(f'  WARN: unreadable event {ev.get("id")}: {type(ex).__name__}: {ex}')
    print(f'month {month}: {len(found)} games listed, {kept} shown')
    return True


def build_day(season, date, events, old):
    """The day file's content, or None when there is nothing to store yet. Raises on a failed summary or parse."""
    by_state = {s: sorted((e for e in events if state_of(e) == s), key=lambda e: (e['date'], e['id']))
                for s in ('final', 'postponed', 'pending')}
    finals, postponed, pending = by_state['final'], by_state['postponed'], by_state['pending']
    if not finals and not (postponed and not pending and date < today_us().isoformat()):
        return None
    stored = {g['id']: g for g in (old or {}).get('games') or []}
    labels, games = None, []
    for ev in finals:
        got, game = parse_game(ev, get_json(f'summary?event={ev["id"]}'))
        prev = stored.get(ev['id'])
        if prev:
            game['highlights'] = espn.merge_highlights(prev.get('highlights') or [], game['highlights'])
        if not game['box']:
            if not (prev and prev.get('box')):
                raise ValueError(f'game {ev["id"]} is final but has no box score')
            print(f'  game {ev["id"]}: no box score this time; keeping the stored one')
            got, game['box'] = old['box_labels'], prev['box']
        if labels and got != labels:
            raise ValueError('box score columns differ between games')
        labels = got
        for side in ('home', 'away'):
            i = labels.index('PTS')
            total = sum(int(r['stats'][i]) for r in game['box'][side] if 'stats' in r and r['stats'][i].isdigit())
            if total != game[side]['score']:
                print(f'  WARN: game {ev["id"]} {game[side]["team"]}: players scored {total}, final {game[side]["score"]}')
        games.append(game)
    day = {'season': season, 'date': date, 'box_labels': labels or [], 'games': games}
    if pending:
        day.update(partial=True, games_remaining=len(pending), pending=[unplayed(e, state=True) for e in pending])
    if postponed:
        day['postponed'] = [unplayed(e) for e in postponed]
    return day


def update_days(season, refetch_all=False):
    days = stored_days(season)
    complete = sorted(d for d, v in days.items() if not v.get('partial'))
    redo = set(complete[-REFETCH_LATEST:]) | {d for d, v in days.items() if v.get('partial')}
    today = today_us()
    everything = refetch_all or not days
    start = datetime(season - 1, 10, 1).date() if everything else (today.replace(day=1) - timedelta(days=1))
    months = set(months_between(start, today)) | {d[:4] + d[5:7] for d in redo}
    events = {}
    fetched = {m: fetch_month(m, season, events) for m in sorted(months)}

    by_day = {}
    for ev in events.values():
        by_day.setdefault(us_day(ev['date']), []).append(ev)
    changed = False
    for date in sorted(set(by_day) | redo):
        old = days.get(date)
        if old and date not in redo and not refetch_all:
            continue
        todays = by_day.get(date, [])
        finals = sum(1 for e in todays if state_of(e) == 'final')
        if old and finals < len(old['games']):
            print(f'day {date}: GUARD: {finals} final games but {len(old["games"])} stored; keeping the old file')
            continue
        try:
            day = build_day(season, date, todays, old)
            if day is None:
                continue
            path = os.path.join(OUT_DIR, f'day_{date}.json')
            if not write_if_changed(path, day, old, one_line_rows=True):
                print(f'day {date}: unchanged')
                continue
        except Exception as ex:
            print(f'day {date}: GUARD: {type(ex).__name__}: {ex}; nothing written for this day')
            continue
        days[date] = day
        changed = True
        rows = sum(len(g['box'][s]) for g in day['games'] for s in ('home', 'away'))
        print(f'day {date}: wrote {len(day["games"])} final'
              + (f', {day["games_remaining"]} remaining' if day.get('partial') else '')
              + (f', {len(day["postponed"])} postponed' if day.get('postponed') else '')
              + f', {rows} box rows, highlights {sum(len(g["highlights"]) for g in day["games"])}')

    if not days:
        print('GUARD: no day with a final game; no day files written')
        return
    write_index(season, days, events, fetched, changed)


def write_index(season, days, events, fetched, changed):
    old = load_json(os.path.join(OUT_DIR, 'index.json')) or {}
    old = old if old.get('season') == season else {}
    dates = sorted(days)
    with_final = [d for d in dates if days[d]['games']]
    done = [d for d in with_final if not days[d].get('partial')]
    current = with_final[-1] if with_final else None

    def upcoming():
        return min((d for d in (us_day(e['date']) for e in events.values() if state_of(e) == 'pending')
                    if current is None or d > current), default=None)

    following = upcoming()
    if following is None:  # month boundary: look one month ahead
        month = next_month(today_us().replace(day=1))
        if month.strftime('%Y%m') not in fetched:
            fetched[month.strftime('%Y%m')] = fetch_month(month.strftime('%Y%m'), season, events)
            following = upcoming()
    if following is None and not all(fetched.values()):
        following = old.get('next_day')
    new = {'season': season, 'label': season_label(season), 'latest_day': done[-1] if done else None,
           'current_day': current, 'next_day': following,
           'days': {d: {'final': len(days[d]['games']), 'pending': len(days[d].get('pending') or []),
                        'postponed': len(days[d].get('postponed') or [])} for d in dates}}
    new['last_changed'] = (utc_now('%Y-%m-%d') if changed or not old.get('last_changed') else old['last_changed'])
    if new != old:
        write_json(os.path.join(OUT_DIR, 'index.json'), new, one_line_rows=True)
    print(f'index: season {season}, {len(dates)} days {dates[0]}..{dates[-1]}, '
          f'{sum(v["final"] for v in new["days"].values())} finals, latest complete {new["latest_day"]}, '
          f'next {new["next_day"]}, last_changed {new["last_changed"]}')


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
    for name, step in (('days', lambda: update_days(season, args.refetch_all)), ('season', lambda: update_season(season))):
        try:
            step()
        except Exception as ex:
            print(f'GUARD: {name}: {type(ex).__name__}: {ex}; keeping existing files')


if __name__ == '__main__':
    main()
    sys.exit(0)
