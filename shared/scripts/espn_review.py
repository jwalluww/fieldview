"""
Shared by the ReView scrapers (nfl/, nba/, nhl/, mls/ and mlb/scripts/scrape_review.py; EPL uses the helpers):
ESPN fetching (full browser header set, ~1 s between requests), JSON read / write-if-changed
helpers, highlight extraction and the stored-clips merge rule, and (NBA, NHL, MLS, MLB) the day-based
pipeline: month discovery, partial / postponed days, the keep-old guards and index.json.

Highlights are ESPN links + thumbnail URLs only (never downloaded/rehosted).
"""
import glob, json, os, time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'en-US,en;q=0.9',
    'Referer': 'https://www.espn.com/',
}
GAP = 1.0  # seconds between requests

_last = [0.0]


def get_json(url, timeout=30, retries=0):
    """GET a JSON document; raises on a network error, a non-2xx status or a non-JSON body.
    retries > 0 tries again (after a longer pause each time) before raising."""
    for attempt in range(retries + 1):
        wait = GAP - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            _last[0] = time.time()
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError):
            if attempt == retries:
                raise
            time.sleep(3 * (attempt + 1))


# ---------------------------------------------------------------- files

def load_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def dumps_rows(value, depth=0):
    """Indented JSON that keeps each record on one line: a list of scalars, or an object holding only
    scalars and lists of scalars (a box score row, a standings row), is not broken up."""
    def scalar(v):
        return not isinstance(v, (dict, list))

    def scalars(v):
        return scalar(v) or (isinstance(v, list) and all(scalar(x) for x in v))

    flat = scalars(value) or (isinstance(value, dict) and all(scalars(v) for v in value.values()))
    if flat or not value:
        return json.dumps(value, ensure_ascii=False)
    pad, end = ' ' * (depth + 1), ' ' * depth
    if isinstance(value, dict):
        body = [f'{pad}{json.dumps(k, ensure_ascii=False)}: {dumps_rows(v, depth + 1)}' for k, v in value.items()]
        return '{\n' + ',\n'.join(body) + f'\n{end}}}'
    return '[\n' + ',\n'.join(pad + dumps_rows(v, depth + 1) for v in value) + f'\n{end}]'


def write_json(path, obj, one_line_rows=False):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        if one_line_rows:
            f.write(dumps_rows(obj))
        else:
            json.dump(obj, f, indent=1, ensure_ascii=False)
        f.write('\n')
    os.replace(tmp, path)


def utc_now(fmt='%Y-%m-%dT%H:%M:%SZ'):
    return datetime.now(timezone.utc).strftime(fmt)


def without_stamp(d):
    return {k: v for k, v in d.items() if k != 'fetched_at'}


def write_if_changed(path, obj, old, one_line_rows=False):
    """Write obj with a fresh fetched_at, unless it equals the stored file apart from that stamp.
    True when written (obj then carries the new stamp)."""
    if old and without_stamp(old) == obj:
        return False
    obj['fetched_at'] = utc_now()
    write_json(path, obj, one_line_rows)
    return True


# ---------------------------------------------------------------- highlights

def highlights(summary, comp):
    """The clips of a game: the summary's videos plus the scoreboard competition's highlights, one per web URL."""
    out, seen = [], set()
    for v in list(summary.get('videos') or []) + list(comp.get('highlights') or []):
        web = ((v.get('links') or {}).get('web') or {}).get('href')
        title = v.get('headline') or v.get('title')
        if not web or not title or web in seen:
            continue
        seen.add(web)
        out.append({'title': title, 'thumbnail': v.get('thumbnail'), 'url': web, 'duration': v.get('duration')})
    return out


def merge_highlights(stored, fresh):
    """ESPN expires and reorders clips: keep stored ones, in stored order (refreshed when still listed),
    and put new ones last."""
    new = {h['url']: h for h in fresh}
    kept = [new.pop(h['url'], h) for h in stored]
    return kept + list(new.values())


# ---------------------------------------------------------------- day-based ReView (NBA, NHL)
#
# One file per US Eastern game day (ESPN's own ?dates= grouping) with at least one final game, or,
# once the date has passed, nothing but postponed games. Games are found by month
# (?dates=YYYYMM&limit=1000; ESPN rejects date ranges): the current and previous month on a normal run,
# every month since the season's first month when nothing is stored yet or with --refetch-all. The latest
# REFETCH_LATEST complete days and any partial day are re-fetched each run; older days never are.

US_DAY = ZoneInfo('America/New_York')
REFETCH_LATEST = 2
SETTLED_UNPLAYED = {'STATUS_POSTPONED', 'STATUS_CANCELED'}


class DaySport:
    """What a day-based scraper supplies to the shared day logic (subclass and fill in)."""
    out_dir = None
    first_month = 10       # discovery starts on the 1st of this month in the season's first calendar year
    time_key = 'tip'       # the game's start-time key in day files
    empty_labels = []      # box_labels of a day with no final game
    max_age_days = None    # re-fetch complete days only while they are at most this many days old (None = always the latest 2)

    def get_json(self, path):
        raise NotImplementedError

    def shown(self, ev):
        """True when ReView shows this scoreboard event (right season type, known teams...)."""
        raise NotImplementedError

    def unplayed_fields(self, ev):
        """Extra keys of a pending / postponed game, between the start time and the teams."""
        return {}

    def team(self, competitor):
        """Our team code for a scoreboard competitor."""
        raise NotImplementedError

    def parse_game(self, ev, summary):
        """-> (box labels or None, game with 'box' None when ESPN has none). Raises when unusable."""
        raise NotImplementedError

    def check_game(self, game, labels):
        """Warnings only (a player total that disagrees with the final score...)."""

    def box_rows(self, game):
        return sum(len(game['box'][s]) for s in ('home', 'away'))

    def state_of(self, ev):
        return state_of(ev)

    def keep_going(self):
        """False stops update_days before its next day (a time-boxed backfill)."""
        return True

    def season_label(self, season):
        return f'{season - 1}-{season % 100:02d}'

    def first_date(self, season):
        """Where a full discovery starts: the 1st of first_month in the season's first calendar year."""
        return datetime(season - 1, self.first_month, 1).date()


def us_day(iso):
    return datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone(US_DAY).strftime('%Y-%m-%d')


def today_us():
    return datetime.now(US_DAY).date()


def sides(comp):
    return {c['homeAway']: c for c in comp['competitors']}


def state_of(ev):
    status = ev['competitions'][0]['status']['type']
    if status.get('name') in SETTLED_UNPLAYED:
        return 'postponed'
    return 'final' if status.get('completed') else 'pending'


def unplayed(sp, ev, state=False):
    """A pending or postponed game: matchup only (a stored live score would be stale)."""
    comp = ev['competitions'][0]
    teams = sides(comp)
    out = {'id': ev['id'], sp.time_key: ev['date']}
    if state:
        out['state'] = comp['status']['type'].get('state')
    out.update(sp.unplayed_fields(ev))
    for side in ('home', 'away'):
        out[side] = {'team': sp.team(teams[side])}
    return out


def stored_days(sp, season):
    out = {}
    for path in glob.glob(os.path.join(sp.out_dir, 'day_*.json')):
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


def fetch_month(sp, month, season, events):
    """Adds the month's shown games of this season to events {id: event}. False when the request fails."""
    try:
        found = sp.get_json(f'scoreboard?dates={month}&limit=1000').get('events') or []
    except Exception as ex:
        print(f'GUARD: month {month}: {type(ex).__name__}: {ex}')
        return False
    kept = 0
    for ev in found:
        try:
            if (ev.get('season') or {}).get('year') == season and sp.shown(ev):
                events[ev['id']] = ev
                kept += 1
        except (KeyError, IndexError, TypeError) as ex:
            print(f'  WARN: unreadable event {ev.get("id")}: {type(ex).__name__}: {ex}')
    print(f'month {month}: {len(found)} games listed, {kept} shown')
    return True


def build_day(sp, season, date, events, old):
    """The day file's content, or None when there is nothing to store yet. Raises on a failed summary or parse."""
    by_state = {s: sorted((e for e in events if sp.state_of(e) == s), key=lambda e: (e['date'], e['id']))
                for s in ('final', 'postponed', 'pending')}
    finals, postponed, pending = by_state['final'], by_state['postponed'], by_state['pending']
    if not finals and not (postponed and not pending and date < today_us().isoformat()):
        return None
    stored = {g['id']: g for g in (old or {}).get('games') or []}
    labels, games = None, []
    for ev in finals:
        got, game = sp.parse_game(ev, sp.get_json(f'summary?event={ev["id"]}'))
        prev = stored.get(ev['id'])
        if prev:
            game['highlights'] = merge_highlights(prev.get('highlights') or [], game['highlights'])
        if not game['box']:
            if not (prev and prev.get('box')):
                raise ValueError(f'game {ev["id"]} is final but has no box score')
            print(f'  game {ev["id"]}: no box score this time; keeping the stored one')
            got, game['box'] = old['box_labels'], prev['box']
        if labels and got != labels:
            raise ValueError('box score columns differ between games')
        labels = got
        sp.check_game(game, labels)
        games.append(game)
    day = {'season': season, 'date': date, 'box_labels': labels or sp.empty_labels, 'games': games}
    if pending:
        day.update(partial=True, games_remaining=len(pending), pending=[unplayed(sp, e, state=True) for e in pending])
    if postponed:
        day['postponed'] = [unplayed(sp, e) for e in postponed]
    return day


def update_days(sp, season, refetch_all=False, all_months=False):
    """all_months looks at the whole season but still skips days already stored (a resumable backfill)."""
    days = stored_days(sp, season)
    complete = sorted(d for d, v in days.items() if not v.get('partial'))
    today = today_us()
    latest = [d for d in complete[-REFETCH_LATEST:]
              if sp.max_age_days is None or (today - datetime.fromisoformat(d).date()).days <= sp.max_age_days]
    redo = set(latest) | {d for d, v in days.items() if v.get('partial')}
    everything = refetch_all or all_months or not days
    start = sp.first_date(season) if everything else (today.replace(day=1) - timedelta(days=1))
    months = set(months_between(start, today)) | {d[:4] + d[5:7] for d in redo}
    events = {}
    fetched = {m: fetch_month(sp, m, season, events) for m in sorted(months)}

    by_day = {}
    for ev in events.values():
        by_day.setdefault(us_day(ev['date']), []).append(ev)
    changed = False
    for date in sorted(set(by_day) | redo):
        old = days.get(date)
        if old and date not in redo and not refetch_all:
            continue
        if not sp.keep_going():
            break
        todays = by_day.get(date, [])
        finals = sum(1 for e in todays if sp.state_of(e) == 'final')
        if old and finals < len(old['games']):
            print(f'day {date}: GUARD: {finals} final games but {len(old["games"])} stored; keeping the old file')
            continue
        try:
            day = build_day(sp, season, date, todays, old)
            if day is None:
                continue
            path = os.path.join(sp.out_dir, f'day_{date}.json')
            if not write_if_changed(path, day, old, one_line_rows=True):
                print(f'day {date}: unchanged')
                continue
        except Exception as ex:
            print(f'day {date}: GUARD: {type(ex).__name__}: {ex}; nothing written for this day')
            continue
        days[date] = day
        changed = True
        rows = sum(sp.box_rows(g) for g in day['games'])
        print(f'day {date}: wrote {len(day["games"])} final'
              + (f', {day["games_remaining"]} remaining' if day.get('partial') else '')
              + (f', {len(day["postponed"])} postponed' if day.get('postponed') else '')
              + f', {rows} box rows, highlights {sum(len(g["highlights"]) for g in day["games"])}')

    if not days:
        print('GUARD: no day with a final game; no day files written')
        return days
    write_index(sp, season, days, events, fetched, changed)
    return days


def write_index(sp, season, days, events, fetched, changed):
    """index.json: {season, label, latest_day (last complete with a final), current_day (last with any final),
    next_day, days{date: {final, pending, postponed}}, last_changed (diff-based)}."""
    old = load_json(os.path.join(sp.out_dir, 'index.json')) or {}
    old = old if old.get('season') == season else {}
    dates = sorted(days)
    with_final = [d for d in dates if days[d]['games']]
    done = [d for d in with_final if not days[d].get('partial')]
    current = with_final[-1] if with_final else None

    def upcoming():
        return min((d for d in (us_day(e['date']) for e in events.values() if sp.state_of(e) == 'pending')
                    if current is None or d > current), default=None)

    following = upcoming()
    if following is None:  # month boundary: look one month ahead
        month = next_month(today_us().replace(day=1))
        if month.strftime('%Y%m') not in fetched:
            fetched[month.strftime('%Y%m')] = fetch_month(sp, month.strftime('%Y%m'), season, events)
            following = upcoming()
    if following is None and not all(fetched.values()):
        following = old.get('next_day')
    new = {'season': season, 'label': sp.season_label(season), 'latest_day': done[-1] if done else None,
           'current_day': current, 'next_day': following,
           'days': {d: {'final': len(days[d]['games']), 'pending': len(days[d].get('pending') or []),
                        'postponed': len(days[d].get('postponed') or [])} for d in dates}}
    new['last_changed'] = (utc_now('%Y-%m-%d') if changed or not old.get('last_changed') else old['last_changed'])
    if new != old:
        write_json(os.path.join(sp.out_dir, 'index.json'), new, one_line_rows=True)
    print(f'index: season {season}, {len(dates)} days {dates[0]}..{dates[-1]}, '
          f'{sum(v["final"] for v in new["days"].values())} finals, latest complete {new["latest_day"]}, '
          f'next {new["next_day"]}, last_changed {new["last_changed"]}')
