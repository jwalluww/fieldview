"""
ReView recon for NHL, EPL, MLS and MLB (read-only; writes nothing to the repo).

    python shared/scripts/recon_review_sports.py --sport nhl|epl|mls|mlb|all [--cache DIR]

Probes ESPN's public site API with the shared header set and ~1 s spacing (espn_review.HEADERS /
GAP) and prints, per sport: 1 scoreboard (date params, limits, grouping, statuses, season types),
2 summary (box score blocks, soccer lineups/formation/key events, highlights and their expiry),
3 standings + leaders, 4 ESPN team code -> our master's code, 5 ESPN athlete id -> master
player_id (direct id, name+team, unique name), 6 offseason / next-season schedule, 7 sizes and a
backfill estimate. Run by .github/workflows/review-recon.yml (job `sports`, workflow_dispatch).
--cache keeps responses on disk for local reruns (never used in the workflow).
"""
import argparse, collections, hashlib, json, os, re, sys, time, unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from espn_review import HEADERS, GAP  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ET = ZoneInfo('America/New_York')
SITE = 'https://site.api.espn.com/apis/site/v2/sports/{}/'
SITE3 = 'https://site.api.espn.com/apis/site/v3/sports/{}/'
STAND = 'https://site.api.espn.com/apis/v2/sports/{}/standings'

SPORTS = {
    # season_kind: 'end' = ESPN season year is the END year (NHL), 'start' = calendar/start year
    'nhl': dict(path='hockey/nhl', master='nhl/data/nhl_players_master.json', team='team_abbr', names=('name',)),
    'epl': dict(path='soccer/eng.1', master='epl/data/epl_players_master.json', team='team_short', names=('name', 'web_name')),
    'mls': dict(path='soccer/usa.1', master='mls/data/mls_players_master.json', team='team_abbreviation', names=('name',)),
    'mlb': dict(path='baseball/mlb', master='mlb/data/mlb_players_master.json', team='team_abbr', names=('name',)),
}

LOG, CACHE_DIR, _last = [], None, [0.0]


def get(url):
    """(status, bytes, json or None); never raises."""
    if CACHE_DIR:
        f = os.path.join(CACHE_DIR, hashlib.md5(url.encode()).hexdigest() + '.json')
        if os.path.exists(f):
            with open(f, encoding='utf-8') as fh:
                s, n, d = json.load(fh)
            LOG.append((s, n, 0.0, True))
            return s, n, d
    wait = GAP - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    t = time.time()
    try:
        r = requests.get(url, headers=HEADERS, timeout=45)
        s, n = r.status_code, len(r.content)
        try:
            d = r.json()
        except ValueError:
            d = None
    except requests.RequestException as ex:
        s, n, d = f'ERR {type(ex).__name__}', 0, None
    _last[0] = time.time()
    LOG.append((s, n, time.time() - t, False))
    if CACHE_DIR and isinstance(s, int):
        with open(f, 'w', encoding='utf-8') as fh:
            json.dump([s, n, d], fh)
    return s, n, d


def kb(n):
    return f'{n / 1024:,.0f}KB'


def comp(e):
    return e['competitions'][0]


def codes(e):
    return [c['team']['abbreviation'] for c in comp(e)['competitors']]


def notes(e):
    return [n.get('headline') for n in comp(e).get('notes', []) if n.get('headline')]


def etday(e):
    return datetime.strptime(e['date'], '%Y-%m-%dT%H:%MZ').replace(tzinfo=timezone.utc).astimezone(ET).strftime('%Y-%m-%d')


def final(e):
    return e['status']['type'].get('completed') and e['status']['type']['state'] == 'post'


def norm(s):
    s = unicodedata.normalize('NFKD', s or '').encode('ascii', 'ignore').decode().lower()
    s = re.sub(r'\b(jr|sr|ii|iii|iv)\b\.?', '', s)
    return re.sub(r'[^a-z]', '', s)


def months_between(a, b):
    out, d = [], a.replace(day=1)
    while d <= b:
        out.append(d.strftime('%Y%m'))
        d = (d + timedelta(days=32)).replace(day=1)
    return out


def section(title, fn):
    print(f'\n--- {title}')
    try:
        fn()
    except Exception as ex:  # keep going: one broken section must not hide the rest
        import traceback
        print(f'  SECTION FAILED {type(ex).__name__}: {ex}')
        traceback.print_exc(limit=2, file=sys.stdout)


class Probe:
    def __init__(self, sport):
        self.sp, self.cfg = sport, SPORTS[sport]
        self.site = SITE.format(self.cfg['path'])
        self.events, self.fin = [], []

    def month(self, m):
        s, n, d = get(self.site + f'scoreboard?dates={m}&limit=1000')
        return (d or {}).get('events', []) if s == 200 else []

    # 1 ------------------------------------------------------------------
    def scoreboard(self):
        s, n, d = get(self.site + 'scoreboard')
        lg = d['leagues'][0]
        cal = lg.get('calendar') or []
        self.season = d['season']
        self.today = datetime.now(ET).replace(tzinfo=None)
        print(f'  default scoreboard: season {d["season"]}, day {d.get("day", {}).get("date")}, {len(d["events"])} events, '
              f'calendarType {lg.get("calendarType")}, {len(cal)} calendar entries '
              f'{(cal[0] if cal and isinstance(cal[0], str) else (cal[0] or {}).get("label")) if cal else ""}..'
              f'{(cal[-1] if cal and isinstance(cal[-1], str) else (cal[-1] or {}).get("label")) if cal else ""}')
        if cal and isinstance(cal[0], dict):
            print('  calendar groups: ' + str([(c.get('label'), len(c.get('entries', []))) for c in cal][:8]))
        start = {'nhl': datetime(self.today.year if self.today.month >= 9 else self.today.year - 1, 9, 1),
                 'epl': datetime(self.today.year if self.today.month >= 7 else self.today.year - 1, 8, 1),
                 'mls': datetime(self.today.year if self.today.month >= 2 else self.today.year - 1, 2, 1),
                 'mlb': datetime(self.today.year if self.today.month >= 3 else self.today.year - 1, 2, 15)}[self.sp]
        end = self.today if self.sp != 'mlb' else min(self.today, datetime(start.year, 11, 30))
        self.months = months_between(start, end)
        ev = {}
        for m in self.months:
            for e in self.month(m):
                ev[e['id']] = e
        self.events = sorted(ev.values(), key=lambda e: e['date'])
        self.fin = [e for e in self.events if final(e)]
        types = collections.Counter((e['season']['type'], e['season'].get('slug')) for e in self.events)
        print(f'  months scanned {self.months[0]}..{self.months[-1]}: {len(self.events)} events, {len(self.fin)} final')
        print('  season types (type, slug): count  ' + '; '.join(f'{k}: {v}' for k, v in sorted(types.items(), key=lambda t: str(t[0]))))
        st = collections.Counter((e['status']['type']['name'], e['status']['type'].get('detail') if not final(e) or e['status']['type'].get('detail') not in ('Final', 'FT', 'Full Time') else e['status']['type']['detail']) for e in self.events)
        print('  statuses (name, detail): ' + '; '.join(f'{k[0]} "{k[1]}" x{v}' for k, v in st.most_common(25)))
        nt = collections.Counter(n for e in self.events for n in notes(e))
        print(f'  competition notes: {dict(nt.most_common(15)) or "none"}')
        last = self.fin[-1] if self.fin else None
        if last:
            day = etday(last)
            s1, n1, d1 = get(self.site + f'scoreboard?dates={day.replace("-", "")}')
            ids1 = {e['id'] for e in (d1 or {}).get('events', [])}
            print(f'  last final {last["id"]} {last["shortName"]} {day}; dates={day.replace("-", "")} -> HTTP {s1} {kb(n1)}, '
                  f'{len(ids1)} events, equals the ET grouping of the month call: {ids1 == {e["id"] for e in self.events if etday(e) == day}}')
        m = self.months[-1]
        s2, n2, d2 = get(self.site + f'scoreboard?dates={m}')
        print(f'  dates={m} without limit -> {len((d2 or {}).get("events", []))} events (with limit=1000: {len(self.month(m))}), {kb(n2)}')
        r = get(self.site + f'scoreboard?dates={m}01-{m}07')
        print(f'  date range dates={m}01-{m}07 -> HTTP {r[0]}')
        if self.sp in ('epl', 'mls'):
            # soccer: is there a matchweek/round grouping on the event?
            e = self.fin[-1]
            wk = {k: comp(e).get(k) for k in ('week', 'round', 'leg', 'groups') if comp(e).get(k)}
            print(f'  event week/round fields: {e.get("week")} {wk or "none"}; season.type per event {e["season"]}')
            for q in ('week=15', 'matchweek=1', 'matchweek=15', 'round=1'):
                s3, n3, d3 = get(self.site + f'scoreboard?{q}')
                print(f'  scoreboard?{q} -> HTTP {s3}, {len((d3 or {}).get("events", []))} events '
                      f'{sorted({etday(x) for x in (d3 or {}).get("events", [])})[:3]}')

    # 2 ------------------------------------------------------------------
    def summary(self):
        fin = self.fin
        last = fin[-1]
        s, n, d = get(self.site + f'summary?event={last["id"]}')
        self.last_summary = d
        print(f'  summary {last["id"]} {last["shortName"]} {etday(last)}: HTTP {s} {kb(n)}; KB by key: ' +
              ', '.join(f'{k} {len(json.dumps(v)) // 1024}' for k, v in sorted(d.items(), key=lambda t: -len(json.dumps(t[1])))))
        bs = d.get('boxscore', {})
        for t in bs.get('teams', [])[:1]:
            st = t.get('statistics', [])
            if st and 'stats' in st[0]:  # MLB: grouped blocks
                for g in st:
                    print(f'  team stats block {g.get("name")}: ' + ', '.join(f'{x.get("abbreviation") or x.get("name")}={x.get("displayValue")}' for x in g.get('stats', [])[:14]))
            else:
                print(f'  team stats ({len(st)}): ' + ', '.join(f'{x.get("name")}={x.get("displayValue")}' for x in st))
        for p in bs.get('players', []):
            blocks = [(b.get('name') or b.get('type') or '?', len(b.get('athletes', [])), b.get('labels')) for b in p['statistics']]
            print(f'  players {p["team"]["abbreviation"]}: ' + '; '.join(f'{b[0]} {b[1]} rows' for b in blocks))
        for b in (bs.get('players') or [{}])[0].get('statistics', []):
            if b.get('athletes'):
                a = b['athletes'][0]
                extra = {k: v for k, v in a.items() if k not in ('athlete', 'stats', 'atBats')}
                print(f'    {b.get("name") or b.get("type")}: labels {b.get("labels")}; row0 {a["athlete"]["displayName"]} id {a["athlete"]["id"]} {extra} stats {a.get("stats")}')
        if d.get('rosters'):
            for r in d['rosters']:
                ro = r.get('roster', [])
                print(f'  roster {r["team"]["abbreviation"]} {r.get("homeAway")}: formation {r.get("formation")!r}, {len(ro)} players, starters {sum(1 for x in ro if x.get("starter"))}, '
                      f'subbedIn {sum(1 for x in ro if x.get("subbedIn"))}, subbedOut {sum(1 for x in ro if x.get("subbedOut"))}, formationPlace on {sum(1 for x in ro if x.get("formationPlace"))}')
            x = d['rosters'][0]['roster'][0]
            print(f'    roster row keys {sorted(x)}; stats {[s.get("name") for s in x.get("stats", [])]}')
            sub = next((x for r in d['rosters'] for x in r['roster'] if x.get('subbedIn')), None)
            if sub:
                print(f'    sub example: {sub["athlete"]["displayName"]} subbedIn {sub.get("subbedIn")} subbedInFor {sub.get("subbedInFor", {}).get("athlete", {}).get("displayName") if isinstance(sub.get("subbedInFor"), dict) else sub.get("subbedInFor")} '
                      f'plays {[(p.get("clock", {}).get("displayValue"), p.get("substitution"), p.get("didScore"), p.get("yellowCard"), p.get("redCard")) for p in sub.get("plays", [])][:3]}')
        if d.get('keyEvents'):
            ke = d['keyEvents']
            print(f'  keyEvents {len(ke)}, types {dict(collections.Counter(k["type"].get("text") for k in ke))}')
            g = [k for k in ke if k.get('scoringPlay')]
            for k in g[:3]:
                print(f'    goal: {k.get("clock", {}).get("displayValue")} team {k.get("team", {}).get("displayName")} participants {[ (p["athlete"]["displayName"], p["athlete"]["id"]) for p in k.get("participants", [])]} text {k.get("text", "")[:110]!r}')
            ex = [k for k in ke if 'Goal' in k['type'].get('text', '') and k.get('scoringPlay')]
            print(f'  scorer field: goals with participants[0] {sum(1 for k in ex if k.get("participants"))}/{len(ex)}; '
                  f'with an assister (participants[1]) {sum(1 for k in ex if len(k.get("participants", [])) > 1)}; goal type texts {sorted({k["type"].get("text") for k in ex})}')
        sc = [x for x in d.get('plays', []) if x.get('scoringPlay')]
        if sc:
            x = sc[0]
            print(f'  plays: {len(d["plays"])}, scoring plays {len(sc)}; first keys {sorted(x)}; text {x.get("text", "")[:110]!r}; '
                  f'participants {[(q.get("athlete", {}).get("displayName") or q.get("athlete", {}).get("id"), q.get("type")) for q in x.get("participants", [])]}')
        if d.get('scoringPlays'):
            sp = d['scoringPlays'][0]
            print(f'  scoringPlays {len(d["scoringPlays"])}; first: keys {sorted(sp)}; text {sp.get("text", "")[:100]!r}; participants {[(p.get("athlete", {}).get("displayName"), p.get("type")) for p in sp.get("participants", [])]}')
        h = d['header']['competitions'][0]
        for c in h['competitors']:
            print(f'  header {c["team"]["abbreviation"]} score {c.get("score")} winner {c.get("winner")} shootout {c.get("shootoutScore")} '
                  f'linescores {[{k: v for k, v in l.items() if k in ("displayValue", "hits", "errors")} for l in c.get("linescores", [])]} '
                  f'record {[r.get("summary") for r in c.get("record", [])]}')
        if self.sp in ('epl', 'mls'):
            print(f'  header details/goals: {len(h.get("details", []))} entries; first {json.dumps((h.get("details") or [None])[0])[:300]}')
        print(f'  leaders in summary: {sorted({l.get("name") for t in d.get("leaders", []) for l in t.get("leaders", [])})}')
        print(f'  plays {len(d.get("plays", []))}, commentary {len(d.get("commentary", []))}, article {"article" in d}, injuries {len(d.get("injuries", []))}, winprobability {len(d.get("winprobability", []))}')
        # highlights across the season: count and expiry by age
        picks = [fin[0], fin[len(fin) // 4], fin[len(fin) // 2], fin[-max(2, len(fin) // 10)], fin[-1]]
        print('  highlights by game age:')
        for e in picks:
            v = (get(self.site + f'summary?event={e["id"]}')[2] or {}).get('videos') or []
            https = all(x.get('links', {}).get('web', {}).get('href', '').startswith('https://') for x in v)
            thumbs = all((x.get('thumbnail') or '').startswith('https://') for x in v)
            print(f'    {etday(e)} {e["shortName"]}: {len(v)} videos, web+thumb https {https and thumbs}, expiry {sorted({(x.get("timeRestrictions") or {}).get("expirationDate", "")[:10] for x in v})}')
        self.special_games()

    def special_games(self):
        want = {'nhl': ('SO', 'OT'), 'mlb': ('/1', 'Postponed', 'Suspended', 'Canceled'), 'epl': ('Postponed', 'Abandoned', 'Canceled'), 'mls': ('Pens', 'AET', 'Postponed', 'Abandoned')}[self.sp]
        seen = set()
        for e in self.events:
            det = e['status']['type'].get('detail', '') + ' ' + e['status']['type']['name']
            for w in want:
                if w.lower() in det.lower() and w not in seen:
                    seen.add(w)
                    print(f'  special "{w}": {e["id"]} {etday(e)} {e["shortName"]} status {e["status"]["type"]["name"]} "{e["status"]["type"].get("detail")}" '
                          f'scores {[c.get("score") for c in comp(e)["competitors"]]} shootout {[c.get("shootoutScore") for c in comp(e)["competitors"]]} notes {notes(e)}')
        print(f'  special statuses not seen this season: {[w for w in want if w not in seen] or "none"}')

    # 3 ------------------------------------------------------------------
    def standings(self):
        y = self.season['year']
        lv = '&level=3' if self.sp in ('nhl', 'mlb') else ''
        d0 = get(STAND.format(self.cfg['path']) + f'?season={y}{lv}')[2] or {}
        if not any(n.get('standings', {}).get('entries') for n in self._nodes(d0)):
            print(f'  season={y} standings have no entries yet (offseason) -> using season={y - 1}')
            y -= 1
        self.st_year = y
        p = self.cfg['path']
        for lvl in ('', '&level=1', '&level=2', '&level=3'):
            s, n, d = get(STAND.format(p) + f'?season={y}{lvl}')
            if s != 200 or not d:
                print(f'  standings season={y}{lvl} -> HTTP {s}')
                continue
            groups = []

            def walk(node, depth=0):
                if node.get('standings'):
                    groups.append((node.get('abbreviation') or node.get('name'), len(node['standings'].get('entries', [])), depth))
                for c in node.get('children', []):
                    walk(c, depth + 1)
            walk(d)
            print(f'  standings season={y}{lvl or " (default)"} -> HTTP {s} {kb(n)}: groups {groups}')
        s, n, d = get(STAND.format(p) + f'?season={y}' + ('&level=3' if self.sp in ('nhl', 'mlb') else ''))
        entries = []

        def collect(node, path):
            if node.get('standings'):
                for e in node['standings'].get('entries', []):
                    entries.append((path + [node.get('abbreviation') or node.get('name')], e))
            for c in node.get('children', []):
                collect(c, path + ([node.get('abbreviation') or node.get('name')] if node.get('name') else []))
        collect(d, [])
        e0 = entries[0][1]
        print(f'  entry stat names: {sorted({x["name"] for x in e0["stats"]})}')
        print(f'  entry keys: {sorted(e0)}; note example: {next((e.get("note") for _, e in entries if e.get("note")), None)}')
        notes_ = collections.Counter((e.get('note') or {}).get('description') for _, e in entries)
        print(f'  notes on entries: {dict(notes_)}')
        rows = []
        for path, e in entries:
            st = {x['name']: x for x in e['stats']}
            rows.append((path[-1] if path else '', e['team']['abbreviation'], st.get('playoffSeed', st.get('rank', {})).get('value'),
                         (st.get('clincher') or {}).get('displayValue'), (st.get('overall') or st.get('total') or {}).get('displayValue'),
                         st.get('points', {}).get('displayValue'), (e.get('note') or {}).get('rank')))
        for r in rows[: (20 if self.sp == 'epl' else 12)]:
            print('    ' + ' | '.join(str(x) for x in r))
        prev = get(STAND.format(p) + f'?season={y - 1}' + ('&level=3' if self.sp in ('nhl', 'mlb') else ''))
        print(f'  previous season standings season={y - 1} -> HTTP {prev[0]} {kb(prev[1])}')
        # leaders
        for u in (*([SITE3.format(p) + f'leaders?season={self.season["year"]}&seasontype=2'] if y != self.season['year'] else []), SITE3.format(p) + f'leaders?season={y}&seasontype=2', SITE3.format(p) + f'leaders?season={y}',
                  SITE3.format(p) + 'leaders', *([SITE.format(p) + f'statistics?season={y}'] if self.sp in ('epl', 'mls') else []),
                  f'https://sports.core.api.espn.com/v2/sports/{p.split("/")[0]}/leagues/{p.split("/")[1]}/seasons/{y}/types/{self.season["type"] if self.sp in ("epl", "mls") else 2}/leaders?limit=10'):
            s, n, d = get(u)
            cats = []
            if d:
                L = d.get('leaders')
                if isinstance(L, dict):
                    L = L.get('categories')
                if isinstance(L, list):
                    cats = L
                elif d.get('stats'):
                    cats = d['stats']
                elif isinstance(d.get('categories'), list):
                    cats = d['categories']
            print(f'  leaders {u.split("/sports/")[1][:90]} -> HTTP {s} {kb(n)}, {len(cats)} categories')
            for c in (cats if isinstance(cats, list) else [])[:14]:
                if not isinstance(c, dict):
                    continue
                ls = c.get('leaders') or []
                a = ls[0] if ls else {}
                ath = (a.get('athlete') or {})
                print(f'      {c.get("name") or c.get("displayName")}: top{len(ls)} {ath.get("displayName") or ath.get("$ref", "")[-40:]} {a.get("displayValue") or a.get("value")}')

    def _nodes(self, d):
        out = [d]
        for c in d.get('children', []):
            out += self._nodes(c)
        return out

    # 4 + 5 ---------------------------------------------------------------
    def load_master(self):
        with open(os.path.join(ROOT, self.cfg['master']), encoding='utf-8') as f:
            m = json.load(f)
        return {str(p['player_id']): p for p in (m.values() if isinstance(m, dict) else m)}

    def mapping(self):
        m = self.load_master()
        tk = self.cfg['team']
        allstar = {'AL', 'NL', 'MLS', 'LMX', 'ASG'}
        espn_codes = collections.Counter(c for e in self.fin for c in codes(e) if c not in allstar)
        print(f'  All-Star sides seen (not teams, dropped): {sorted({c for e in self.fin for c in codes(e)} & allstar) or "none"}')
        ours = sorted({p.get(tk) for p in m.values()})
        # sample = the latest day (or matchweek-ish span for soccer) with at least 5 finals; for MLB prefer a regular-season day
        pool = [e for e in self.fin if e['season']['type'] == 2] if self.sp in ('nhl', 'mlb') else self.fin
        byday = collections.defaultdict(list)
        for e in pool:
            byday[etday(e)].append(e)
        days = [d for d in sorted(byday) if len(byday[d]) >= (5 if self.sp != 'mls' else 2)]
        sample_days = days[-1:] if self.sp in ('nhl', 'mlb') else days[-3:]
        sample = [e for d in sample_days for e in byday[d]]
        rows, sizes = [], []
        for e in sample:
            s, n, d = get(self.site + f'summary?event={e["id"]}')
            sizes.append((n, self.stored_estimate(d), e))
            if self.sp in ('epl', 'mls'):
                for r in d.get('rosters', []):
                    for x in r.get('roster', []):
                        rows.append((x['athlete']['id'], x['athlete']['displayName'], r['team']['abbreviation'], x.get('starter') or x.get('subbedIn')))
            else:
                for p in d['boxscore'].get('players', []):
                    for b in p['statistics']:
                        for a in b.get('athletes', []):
                            rows.append((a['athlete']['id'], a['athlete']['displayName'], p['team']['abbreviation'], True))
        self.sizes = sizes
        # team code map inferred from roster overlap (name match, any team), then compared with the codes
        byname = collections.defaultdict(list)
        for pid, p in m.items():
            for k in self.cfg['names']:
                if p.get(k):
                    byname[norm(p[k])].append(pid)
        vote = collections.defaultdict(collections.Counter)
        for _, name, t, _ in rows:
            for pid in byname.get(norm(name), []):
                vote[t][m[pid].get(tk)] += 1
        inferred = {t: c.most_common(1)[0][0] for t, c in vote.items() if c}
        for t in sorted(set(espn_codes) - set(ours) - set(inferred)):
            s, nb, d = get(self.site + f'teams/{t}/roster')
            names = [a.get('displayName') for a in (d or {}).get('athletes', []) if isinstance(a, dict) and a.get('displayName')]
            names += [i.get('displayName') for a in (d or {}).get('athletes', []) if isinstance(a, dict) for i in a.get('items', [])]
            c = collections.Counter(m[pid].get(tk) for nm in names for pid in byname.get(norm(nm), []))
            if c:
                inferred[t] = c.most_common(1)[0][0] + ' (roster)'
        print(f'  ESPN codes this season ({len(espn_codes)}): {sorted(espn_codes)}')
        print(f'  master codes ({len(ours)}): {ours}')
        mism = {c: inferred.get(c, '?') for c in sorted(espn_codes) if c not in ours}
        print(f'  ESPN codes not in the master: {mism or "none"} (right side = master code most common among name-matched players in the sample, ? = not in the sample)')
        print(f'  master codes ESPN never used: {sorted(set(ours) - set(espn_codes)) or "none"}')
        wrong = {t: c for t, c in inferred.items() if t in ours and c != t}
        print(f'  same code but the roster overlap points elsewhere: {wrong or "none"}')
        cmap = {**{c: c for c in ours}, **{c: v.split(' ')[0] for c, v in mism.items() if v != '?'}}
        # id mapping tiers
        bylast = collections.defaultdict(list)
        for pid, p in m.items():
            nm = (p.get(self.cfg['names'][0]) or '').split()
            if nm:
                bylast[(norm(nm[-1]), p.get(tk))].append(pid)
        toks = lambda s: {norm(w) for w in re.split(r'[\s\-]+', s or '') if len(norm(w)) > 1}
        byteam = collections.defaultdict(list)
        for pid, p in m.items():
            byteam[p.get(tk)].append((pid, set().union(*[toks(p.get(k)) for k in self.cfg['names']])))
        direct = by_team = by_name = by_last = by_tok = absent = 0
        miss, played_miss = [], []
        for pid, name, t, played in rows:
            if pid in m:
                direct += 1
                continue
            cands = byname.get(norm(name), [])
            ct = [c for c in cands if m[c].get(tk) == cmap.get(t, t)]
            if len(ct) == 1:
                by_team += 1
            elif len(cands) == 1:
                by_name += 1
            elif len(bylast.get((norm(name.split()[-1]), cmap.get(t, t)), [])) == 1:
                by_last += 1
            elif len([pid for pid, ts in byteam.get(cmap.get(t, t), []) if (toks(name) <= ts or ts <= toks(name)) and len(toks(name) & ts) >= 1]) == 1:
                by_tok += 1
            else:
                if not cands and not bylast.get((norm(name.split()[-1]), cmap.get(t, t))):
                    absent += 1
                miss.append((name, t, len(cands)))
                if played:
                    played_miss.append(name)
        n = len(rows)
        print(f'  sample {sample_days} ({len(sample)} games, {n} player rows): ESPN id == master player_id {direct} ({100 * direct / max(n, 1):.1f}%), '
              f'else unique name+team {by_team}, else unique name {by_name}, else unique last name+team {by_last}, else unique token-subset+team {by_tok}, unmatched {len(miss)} ({100 * len(miss) / max(n, 1):.1f}%; {len(played_miss)} of them played; '
              f'{absent} have no same-surname player on that team in the master at all, i.e. likely not in our master)')
        print(f'  unmatched examples: {miss[:15]}')
        if direct == 0 and rows:
            # crosswalk hunt: does ESPN's athlete record carry another id?
            pid = rows[0][0]
            s, nb, d = get(f'https://site.web.api.espn.com/apis/common/v3/sports/{self.cfg["path"]}/athletes/{pid}')
            ath = (d or {}).get('athlete', {})
            print(f'  athlete {pid} common/v3 -> HTTP {s}; keys {sorted(ath)[:40]}; externalIds/alternateIds {ath.get("externalIds")} {ath.get("alternateIds")} guid {ath.get("guid")}')
            s, nb, d = get(f'https://sports.core.api.espn.com/v2/sports/{self.cfg["path"].split("/")[0]}/leagues/{self.cfg["path"].split("/")[1]}/athletes/{pid}')
            print(f'  athlete core -> HTTP {s}; id-like keys {({k: v for k, v in (d or {}).items() if "id" in k.lower() and not isinstance(v, (dict, list))})}')

    def stored_estimate(self, d):
        """Bytes of what a ReView day file would keep for this game (one-line rows, like the NBA file)."""
        keep = {'header': [(c['team']['abbreviation'], c.get('score'), [l.get('displayValue') for l in c.get('linescores', [])]) for c in d['header']['competitions'][0]['competitors']]}
        bs = d.get('boxscore', {})
        keep['team_stats'] = [[(x.get('name'), x.get('displayValue')) for x in t.get('statistics', [])] for t in bs.get('teams', [])]
        keep['box'] = [[(a['athlete']['id'], a['athlete']['displayName'], a.get('stats')) for b in p['statistics'] for a in b.get('athletes', [])] for p in bs.get('players', [])]
        keep['lineups'] = [[(x['athlete']['id'], x['athlete']['displayName'], x.get('position', {}).get('abbreviation'), x.get('formationPlace'), x.get('starter'), x.get('subbedIn'),
                             [(s.get('name'), s.get('value')) for s in x.get('stats', []) if s.get('value')]) for x in r.get('roster', [])] for r in d.get('rosters', [])] if self.sp in ('epl', 'mls') else []
        keep['events'] = [(k['type'].get('text'), k.get('clock', {}).get('displayValue'), k.get('text'), [p['athlete']['id'] for p in k.get('participants', [])]) for k in d.get('keyEvents', [])] + \
                         [(s.get('period', {}).get('number'), s.get('clock', {}).get('displayValue'), s.get('text')) for s in d.get('scoringPlays', [])]
        keep['videos'] = [(v.get('headline'), v.get('thumbnail'), v.get('links', {}).get('web', {}).get('href'), v.get('duration')) for v in d.get('videos', [])]
        return len(json.dumps(keep, ensure_ascii=False))

    # 6 ------------------------------------------------------------------
    def offseason(self):
        y = self.today.year
        probe = {'mlb': [f'{y + 1}02', f'{y + 1}03', f'{y + 1}04', f'{y}11'], 'mls': [f'{y}12', f'{y + 1}01', f'{y + 1}02', f'{y + 1}03'],
                 'nhl': [f'{y + 1}03', f'{y + 1}04', f'{y + 1}05'], 'epl': [f'{y + 1}05', f'{y + 1}06']}[self.sp]
        for m in probe:
            ev = self.month(m)
            t = collections.Counter((e['season']['year'], e['season']['type'], e['season'].get('slug')) for e in ev)
            st = collections.Counter(e['status']['type']['name'] for e in ev)
            print(f'  {m}: {len(ev)} events, first {ev[0]["date"][:10] if ev else "-"}, last {ev[-1]["date"][:10] if ev else "-"}; types {dict(t)}; statuses {dict(st)}; notes {dict(collections.Counter(n for e in ev for n in notes(e)).most_common(4))}')
        if self.sp == 'mlb':
            # last season's postseason + whether the previous season's summaries/standings still answer
            post = [e for e in self.fin if e['season']['type'] == 3]
            print(f'  {self.months[0][:4]} postseason finals {len(post)}, last {post[-1]["date"][:10] if post else "-"} {post[-1]["shortName"] if post else ""}; notes {sorted({n for e in post for n in notes(e)})[:6]}')
            reg = [e for e in self.fin if e['season']['type'] == 2]
            print(f'  {self.months[0][:4]} regular-season finals {len(reg)} on {len({etday(e) for e in reg})} days ({reg[0]["date"][:10]}..{reg[-1]["date"][:10]})')
            old = reg[0]
            s, n, d = get(self.site + f'summary?event={old["id"]}')
            print(f'  opening-day summary {old["id"]} still answers: HTTP {s} {kb(n)}, box blocks {[len(b.get("athletes", [])) for p in (d or {}).get("boxscore", {}).get("players", []) for b in p["statistics"]]}')
        if self.sp == 'mls':
            later = [e for e in self.events if not final(e)]
            print(f'  still to play this season: {[(etday(e), e["shortName"], e["season"].get("slug"), notes(e)) for e in later][:8]}')
            others = {}
            for lg in ('usa.open', 'concacaf.leagues.cup', 'concacaf.champions', 'mls.all-star'):
                s, n, d = get(SITE.format('soccer/' + lg) + f'scoreboard?dates={self.months[0][:4]}')
                others[lg] = (s, len((d or {}).get('events', [])))
            print(f'  other MLS-club competitions are separate leagues (not in usa.1): {others}')

    # 7 ------------------------------------------------------------------
    def size(self):
        z = self.sizes
        raw = [n for n, _, _ in z]
        kept = [k for _, k, _ in z]
        print(f'  summary download per game: min/avg/max {kb(min(raw))}/{kb(sum(raw) / len(raw))}/{kb(max(raw))} over {len(z)} games')
        print(f'  stored estimate per game (box/lineups, team stats, events, video links; one-line rows): min/avg/max {kb(min(kept))}/{kb(sum(kept) / len(kept))}/{kb(max(kept))}')
        games = {'nhl': 1312 + 85, 'epl': 380, 'mls': 540, 'mlb': 2430 + 45}[self.sp]
        per_day = {'nhl': 8, 'epl': 10, 'mls': 12, 'mlb': 14}[self.sp]
        avg = sum(kept) / len(kept)
        resp = [t for s, n, t, c in LOG if not c] or [0.4]
        rt = sum(resp) / len(resp)
        print(f'  typical stored day/matchweek ({per_day} games): ~{kb(per_day * avg)}; full season ({games} games): ~{games * avg / 1e6:.1f} MB stored, '
              f'{games} summaries ~{games * sum(raw) / len(raw) / 1e6:.0f} MB downloaded, ~{games * (GAP + rt) / 60:.0f} min at 1 s spacing')
        print(f'  this season so far: {len(self.fin)} finals -> backfill ~{len(self.fin) * (GAP + rt) / 60:.0f} min, ~{len(self.fin) * avg / 1e6:.1f} MB stored')

    def run(self):
        print(f'\n========== {self.sp.upper()} ({self.cfg["path"]})')
        for title, fn in (('1. scoreboard', self.scoreboard), ('2. summary', self.summary), ('3. standings + leaders', self.standings),
                          ('4+5. team codes, id mapping', self.mapping), ('6. offseason / schedule', self.offseason), ('7. size', self.size)):
            section(title, fn)


def main():
    global CACHE_DIR
    ap = argparse.ArgumentParser()
    ap.add_argument('--sport', default='all', choices=list(SPORTS) + ['all'])
    ap.add_argument('--cache')
    a = ap.parse_args()
    if a.cache:
        CACHE_DIR = a.cache
        os.makedirs(CACHE_DIR, exist_ok=True)
    for sp in (SPORTS if a.sport == 'all' else [a.sport]):
        n0 = len(LOG)
        Probe(sp).run()
        live = [x for x in LOG[n0:] if not x[3]]
        print(f'\n  [{sp}] requests {len(LOG) - n0} ({len(live)} live), statuses {dict(collections.Counter(s for s, *_ in LOG[n0:]))}, {sum(n for _, n, *_ in LOG[n0:]) / 1e6:.0f} MB')


if __name__ == '__main__':
    main()
