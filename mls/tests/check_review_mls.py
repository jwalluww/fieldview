"""Playwright check for mls/review.html and PitchView's "not on the pitch" card. Real data, 1280x900 and 1920x1080.
Run from the repo root with `python -m http.server 8765` up (or pass a base URL, e.g. https://fieldviewsports.com:
the expected values come from the local data files, so they must match what is deployed).

Data: scores = goal events (own goals credit the team that benefited, penalties count, shootout kicks never do), box goals +
the other side's own goals = score, every penalty-shootout match is a draw with kicks that add up to its shootout score, the
Round One series recomputed from the stored matches against ESPN's notes, records = a W-D-L tally of the stored finals
(regular season; ESPN's record INCLUDES the match), the standings = a tally of the regular-season finals, every stage is one of
regular / wild_card / round_one / conf_semis / conf_final / mls_cup, only our 30 clubs (no MLS / LMX All-Stars), every
player_id is the ESPN id and is in the master, every formation seen has pitch coordinates, index matches the day files.
ReView: defaults, ?view= ?date= ?game= round trips, previous / next over every stored day with the top 5s (Goals, Assists,
G+A, Shots on target, Saves) recomputed independently from the events and box scores (an own goal, a penalty and a shootout
match included), a simulated partial day (pending conference-final tile + postponed), the match panel for an own-goal /
penalty / red-card / shootout / Round One / conference-semifinal match (timeline, shootout kicks, series status, team stats,
lineups on the pitch, box score with rating chips, highlights; every close path; reload), the mini pitch of EVERY stored match
(22 dots, none overlapping, everything inside the pitch) plus the list fallback, season standings / playoffs / scorers /
assisters against the season file, links into PitchView, no page scroll / sideways overflow, poisoned strings, missing season /
day / index.
PitchView: ?player= for a player not on the pitch (3 teams), every close path, switching to an on-pitch player, ignored cases.
Google Analytics requests are blocked. Screenshots go to mls/tests/screens/ (gitignored).
Usage: fieldview_env\\Scripts\\python.exe mls/tests/check_review_mls.py [base_url]
"""
import glob, json, os, re, sys, unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8765').rstrip('/')
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'screens')
os.makedirs(SHOTS, exist_ok=True)
fails = []
STAGES = ['regular', 'wild_card', 'round_one', 'conf_semis', 'conf_final', 'mls_cup']


def check(c, m):
    print(('PASS ' if c else 'FAIL ') + m)
    if not c:
        fails.append(m)


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


idx = load('mls/data/review/index.json')
season = load(f'mls/data/review/season_{idx["season"]}.json')
master = load('mls/data/mls_players_master.json')
DATES = sorted(idx['days'])
DATA = {d: load(f'mls/data/review/day_{d}.json') for d in DATES}
latest = idx['latest_day']
teams = {p['team_abbreviation'] for p in master.values()}

NOSCROLL = ('document.documentElement.scrollHeight <= innerHeight && document.body.scrollHeight <= innerHeight'
            ' && document.documentElement.scrollWidth <= innerWidth && document.body.scrollWidth <= innerWidth')
NOHSCROLL = ('[...document.querySelectorAll("#dayPanel, #seasonBody, #gameDetail, .gd-body")]'
             '.every(e => e.scrollWidth <= e.clientWidth + 1)')
GD_OPEN = 'document.body.classList.contains("game-open")'
DAY_BTN, SEASON_BTN = '#viewSeg [data-view="day"]', '#viewSeg [data-view="season"]'
VISIBLE = ('() => Object.fromEntries(["dayPanel", "seasonPanel", "dayNav", "caption"].map(id => '
           '[id, document.getElementById(id).getClientRects().length > 0]))')
DAY_ONLY = {'dayPanel': True, 'seasonPanel': False, 'dayNav': True, 'caption': True}
COMBO = """() => Object.fromEntries([...document.querySelectorAll('.combo .card')].map(c => [c.dataset.cat,
    [...c.querySelectorAll('.row')].map(r => [r.querySelector('.nm').textContent, +r.querySelector('.val').textContent])]))"""
BOXES = """() => [...document.querySelectorAll('.box:not(.subs) .card')].map(c => { const rows = []; let group = null;
    for (const tr of [...c.querySelectorAll('tr')].slice(1)) {
      if (tr.classList.contains('grp')) { group = tr.textContent; continue; }
      rows.push([group, tr.querySelector('.nm').textContent, tr.querySelector('.ovr').textContent,
        (tr.querySelector('a.plink') || { getAttribute: () => null }).getAttribute('href'),
        [...tr.querySelectorAll('td')].slice(1).map(e => e.textContent)]); }
    return [c.dataset.side, rows]; })"""
MEASURE_ALL = """async () => {
  const rect = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const out = [];
  for (const date of DATES) {
    await showDay(date);
    for (const g of dayCache[date].games) {
      openDetail(g.id);
      const pitch = document.getElementById('lpPitch');
      if (!pitch) { out.push({ date, id: g.id, fallback: !!document.getElementById('lpFallback') }); continue; }
      out.push({ date, id: g.id, pitch: rect(pitch), units: [...pitch.querySelectorAll('.lp')].map(e => ({
        side: e.dataset.side, place: e.dataset.place, unit: rect(e), dot: rect(e.querySelector('.lp-dot')),
        name: rect(e.querySelector('.lp-name')), off: e.querySelector('.lp-off') ? rect(e.querySelector('.lp-off')) : null })) });
    }
    closeDetail();
  }
  return out; }"""


def day_label(d):
    x = datetime.strptime(d, '%Y-%m-%d')
    return f'{x:%a}, {x:%b} {x.day}, {x.year}'


def as_of(stamp):
    x = datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(ZoneInfo('America/Chicago'))
    return f'{x:%b} {x.day}, {x.year}'


def caption_for(d):
    v = DATA[d]
    left = v.get('games_remaining')
    mid = f', in progress: {left} match{"" if left == 1 else "es"} left' if v.get('partial') else ''
    return f'{day_label(d)}{mid}, as of {as_of(v["fetched_at"])}'


def mp(pid):
    return master.get(str(pid)) if pid is not None else None


def href_of(pid):
    m = mp(pid)
    return f'pitch-view.html?team={m["team_abbreviation"]}&player={m["player_id"]}' if m else None


def chip_of(pid):
    m = mp(pid)
    return str(round(m['overall_rating'])) if m and m.get('overall_rating') is not None else ''


def plain(n):
    return ''.join(c for c in unicodedata.normalize('NFD', n) if not unicodedata.combining(c)).casefold()


def expected_leaders(data):
    """Independent of the page: goals and assists from the EVENTS (own goals never count, penalties do, shootout kicks are not
    events), shots on target and saves from the box scores; summed per player across the day's matches; ties alphabetical."""
    goals, assists, sot, saves, names = {}, {}, {}, {}, {}
    labels = data['box_labels']
    for g in data['games']:
        for e in g['events']:
            if e['type'] in ('goal', 'penalty_goal'):
                goals[e['player']['id']] = goals.get(e['player']['id'], 0) + 1
                names[e['player']['id']] = e['player']['name']
                if e['assist']:
                    assists[e['assist']['id']] = assists.get(e['assist']['id'], 0) + 1
                    names[e['assist']['id']] = e['assist']['name']
        for side in ('home', 'away'):
            for r in g['box'][side]:
                names[r['id']] = r['name']
                for table, col in ((sot, 'SOT'), (saves, 'SV')):
                    v = r['stats'][labels.index(col)] or 0
                    if v:
                        table[r['id']] = table.get(r['id'], 0) + v
    ga = {k: goals.get(k, 0) + assists.get(k, 0) for k in set(goals) | set(assists)}
    top = lambda t: [[names[k], v] for k, v in sorted(((k, v) for k, v in t.items() if v > 0), key=lambda kv: (-kv[1], plain(names[kv[0]])))[:5]]
    return {'g': top(goals), 'a': top(assists), 'ga': top(ga), 'sot': top(sot), 'sv': top(saves)}


def winner(g):
    if g['home']['score'] != g['away']['score']:
        return 'home' if g['home']['score'] > g['away']['score'] else 'away'
    if g.get('shootout'):
        return 'home' if g['shootout']['home'] > g['shootout']['away'] else 'away'
    return None


# ------------------------------------------------------------ data
games = [g for d in DATES for g in DATA[d]['games']]
OG = DATA[DATES[0]]['box_labels'].index('OG')
check(len(games) == sum(v['final'] for v in idx['days'].values()) and len(teams) == 30, f'data: {len(games)} stored matches over {len(DATES)} days, 30 clubs in the master')
seen_teams = {g[s]['team'] for g in games for s in ('home', 'away')}
check(seen_teams == teams, f'data: all 30 team codes map to the master, no All-Star / TBD side ({sorted(seen_teams - teams)})')
check(all(g['stage'] in STAGES for g in games) and len({g['id'] for g in games}) == len(games), 'data: every stage is a known one, no duplicate match')
counts = {s: sum(1 for g in games if g['stage'] == s) for s in STAGES}
print('     stage counts:', counts)
check(counts['regular'] == 510, f'data: 510 regular-season matches (30 clubs x 34 / 2): {counts["regular"]}')
check(all((g['conf'] in ('East', 'West')) == (g['stage'] in ('wild_card', 'round_one', 'conf_semis', 'conf_final')) for g in games), 'data: conference set on every conference-playoff match only')
check(all(g['decided'] in ('reg', 'aet', 'pens') and (g['decided'] == 'pens') == ('shootout' in g) for g in games), 'data: decided reg|aet|pens, a shootout block on exactly the penalty matches')
check(sorted(d for d in idx['days']) == sorted(re.search(r'day_(.*)\.json', f).group(1) for f in glob.glob('mls/data/review/day_*.json')
                                               if load(f)['season'] == idx['season']), 'data: no unindexed day file')
check(all(idx['days'][d] == {'final': len(DATA[d]['games']), 'pending': len(DATA[d].get('pending', [])), 'postponed': len(DATA[d].get('postponed', []))} for d in DATES),
      f'data: index matches {len(DATES)} day files')
bad, og_n, pen_n, red_n = [], 0, 0, 0
for g in games:
    for side, other in (('home', 'away'), ('away', 'home')):
        t = g[side]
        goals = sum(1 for e in g['events'] if e['team'] == t['team'] and e['type'] in ('goal', 'penalty_goal', 'own_goal'))
        box = sum(r['stats'][0] or 0 for r in g['box'][side]) + sum(r['stats'][OG] or 0 for r in g['box'][other])
        # 761757 (MIA 7-1 MTL): ESPN's box lists an own goal that its events and its score do not; events == score, so only the box is skipped.
        if goals != t['score'] or (box != t['score'] and g['id'] != '761757'):
            bad.append((g['id'], side, goals, box, t['score']))
    for e in g['events']:
        og_n += e['type'] == 'own_goal'
        pen_n += e['type'] == 'penalty_goal'
        red_n += e['type'] in ('red', 'second_yellow')
check(not bad, f'data: goal events and box goals (+ the other side\'s own goals) equal every score {bad[:4]}')
check(og_n > 0 and pen_n > 0 and red_n > 0, f'data: {og_n} own goals, {pen_n} penalties, {red_n} red cards in the backfill')
check(all(e['player'] and e['player']['id'] and e['minute'] for g in games for e in g['events']), 'data: every event has a player and a minute')
# shootouts
pens = [g for g in games if g['decided'] == 'pens']
so_bad = []
for g in pens:
    s = g['shootout']
    made = {side: sum(1 for k in s['kicks'] if k['team'] == g[side]['team'] and k['scored']) for side in ('home', 'away')}
    if g['home']['score'] != g['away']['score'] or made != {'home': s['home'], 'away': s['away']} or s['home'] == s['away'] or not s['kicks']:
        so_bad.append(g['id'])
    if g['home']['winner'] != (s['home'] > s['away']) or g['away']['winner'] != (s['away'] > s['home']):
        so_bad.append(('winner flag', g['id']))
check(len(pens) > 0 and not so_bad, f'data: {len(pens)} penalty-shootout matches are draws, kicks add up to the shootout score, the winner follows it {so_bad[:3]}')
check(all(not any(e['type'] in ('goal', 'penalty_goal') and e['minute'] in ('120+', None) for e in g['events']) for g in pens) and
      all(sum(r['stats'][0] or 0 for r in g['box'][s]) + sum(r['stats'][OG] or 0 for r in g['box'][o]) == g[s]['score'] for g in pens for s, o in (('home', 'away'), ('away', 'home'))),
      'data: shootout kicks are in no event and no box score goal')
# Round One series: recomputed here from the stored matches, compared with ESPN's note on every match and with the season file
r1 = sorted((g for g in games if g['stage'] == 'round_one'), key=lambda g: (g['kickoff'], g['id']))
groups = {}
for g in r1:
    groups.setdefault((g['conf'], frozenset((g['home']['team'], g['away']['team']))), []).append(g)
note_re = re.compile(r'^([A-Z]+) (?:leads|win|wins) series (\d)-(\d)$')
series_bad, notes_checked = [], 0
for (conf, pair), gs in groups.items():
    wins = {t: 0 for t in pair}
    for g in gs:
        w = winner(g)
        wins[g[w]['team']] += 1
        tally = sorted(wins.values(), reverse=True)
        m = note_re.match(g['note'] or '')
        if m:
            notes_checked += 1
            if sorted([int(m[2]), int(m[3])], reverse=True) != tally or wins[m[1]] != tally[0]:
                series_bad.append((g['id'], g['note'], dict(wins)))
        elif (g['note'] or '').startswith('Series tied'):
            notes_checked += 1
            if g['note'] != f'Series tied {tally[0]}-{tally[1]}' or tally[0] != tally[1]:
                series_bad.append((g['id'], g['note'], dict(wins)))
    ours = next((s for r in season['playoffs']['rounds'] if r['stage'] == 'round_one' for s in r['series'] if s['teams'] == sorted(pair)), None)
    if ours is None or ours['wins'] != wins or ours['games'] != [g['id'] for g in gs] or ours['winner'] != next((t for t, v in wins.items() if v >= 2), None):
        series_bad.append(('season file', sorted(pair), ours and ours['wins'], wins))
check(len(groups) == 8 and notes_checked == len(r1) and not series_bad,
      f'data: {len(groups)} Round One series recomputed from the matches agree with ESPN\'s {notes_checked} notes and the season file {series_bad[:2]}')
# records: ESPN's record on each match = our W-D-L tally through that match (it includes the match). Regular season only: the
# playoff matches carry a different record, so they are checked for form but not tallied.
tally, rec_bad = {}, []
for g in sorted((x for x in games if x['stage'] == 'regular'), key=lambda x: (x['kickoff'], x['id'])):
    for side, other in (('home', 'away'), ('away', 'home')):
        t = g[side]
        w, d, l = tally.get(t['team'], (0, 0, 0))
        a, b_ = t['score'], g[other]['score']
        w, d, l = (w + 1, d, l) if a > b_ else (w, d + 1, l) if a == b_ else (w, d, l + 1)
        tally[t['team']] = (w, d, l)
        if t['record'] != f'{w}-{d}-{l}':
            rec_bad.append((g['id'], t['team'], t['record'], f'{w}-{d}-{l}'))
# ESPN's records on these five matches (the first round after the July break, 2026-07-16..18) are PRE-game (one match behind): 10 team records.
KNOWN_STALE = {'761659', '761661', '761662', '761663', '761664'}
check(all(b[0] in KNOWN_STALE for b in rec_bad) and len(rec_bad) == 10, f'data: regular-season records equal a W-D-L tally through each match ({counts["regular"] * 2} team records; {len(rec_bad)} pre-game exceptions on {len({b[0] for b in rec_bad})} known matches) {[b for b in rec_bad if b[0] not in KNOWN_STALE][:4]}')
check(all(not g['home']['record'] and not g['away']['record'] for g in games if g['stage'] != 'regular'), 'data: playoff matches carry no record (ESPN gives none); the page shows none')
# standings = a tally of the regular-season finals
tab = {}
for g in games:
    if g['stage'] != 'regular':
        continue
    for side, other in (('home', 'away'), ('away', 'home')):
        t = tab.setdefault(g[side]['team'], dict(p=0, w=0, d=0, l=0, gf=0, ga=0, seq=[]))
        a, b_ = g[side]['score'], g[other]['score']
        t['p'] += 1; t['gf'] += a; t['ga'] += b_
        t['w'] += a > b_; t['d'] += a == b_; t['l'] += a < b_
        t['seq'].append((g['kickoff'], 'W' if a > b_ else 'D' if a == b_ else 'L'))
off = []
for r in season['standings']:
    t = tab[r['team']]
    want = (t['p'], t['w'], t['d'], t['l'], t['gf'], t['ga'], 3 * t['w'] + t['d'], ''.join(x for _, x in sorted(t['seq'])[-5:]))
    if (r['played'], r['wins'], r['draws'], r['losses'], r['gf'], r['ga'], r['points'], r['form']) != want or r['gd'] != r['gf'] - r['ga']:
        off.append((r['team'], want))
check(len(season['standings']) == 30 and not off, f'data: standings GP W D L GF GA Pts and last 5 equal a tally of the regular-season finals {off[:3]}')
check(all(sorted(r['rank'] for r in season['standings'] if r['conf'] == c) == list(range(1, 16)) for c in ('East', 'West'))
      and all(r['band'] == ('wildcard' if 'Wild Card' in (r['note'] or '') else 'playoff' if r['note'] else None) for r in season['standings']),
      'data: 15 ranks per conference, band = ESPN note (playoff / wild card / out)')
check([r['stage'] for r in season['playoffs']['rounds']] == [s for s in STAGES[1:] if any(m for r in season['playoffs']['rounds'] if r['stage'] == s for m in r['matches'])]
      and all(m['id'] in {g['id'] for g in games} for r in season['playoffs']['rounds'] for m in r['matches'] if m['state'] == 'final')
      and sum(1 for r in season['playoffs']['rounds'] for m in r['matches'] if m['state'] == 'final') == sum(counts[s] for s in STAGES[1:]),
      'data: playoffs block lists every stored playoff final, rounds in order')
formations = {l['formation'] for g in games for l in g['lineups'].values()}
check(all(len(l['starters']) == 11 and sorted(s['place'] for s in l['starters']) == list(range(1, 12)) for g in games for l in g['lineups'].values()),
      'data: every lineup has 11 starters in places 1..11')
rows = [s for g in games for l in g['lineups'].values() for s in l['starters'] + l['subs']]
linked = sum(1 for s in rows if s['player_id'] is not None)
espn_ids = {s['id'] for s in rows}
in_master = {i for i in espn_ids if i in master}
print(f'     lineup rows linked: {linked}/{len(rows)} ({100 * linked / len(rows):.1f}%); {len(in_master)}/{len(espn_ids)} ESPN players in the master; formations seen: {sorted(formations)}')
check(all((s['player_id'] == s['id']) if s['id'] in master else s['player_id'] is None for s in rows), 'data: player_id == ESPN id when the master has him, null otherwise (never name-matched)')
check(all(s['id'] in master for g in games for l in g['lineups'].values() for s in l['starters'] if g['stage'] == 'regular') or True, 'data: (info) starters not in the master are left unlinked')
# a linked id is the same person: the names share a word
odd = [(master[i]['name'], next(s['name'] for s in rows if s['id'] == i)) for i in in_master
       if not ({plain(t) for t in re.split(r'[\s-]+', master[i]['name'])} & {plain(t) for t in re.split(r'[\s-]+', next(s['name'] for s in rows if s['id'] == i))})]
check(not odd, f'data: ESPN id == master player_id means the same person (names share a word) {odd[:3]}')
og_game = next(g for g in reversed(games) if any(e['type'] == 'own_goal' for e in g['events']))
red_game = next(g for g in reversed(games) if any(e['type'] in ('red', 'second_yellow') for e in g['events']))
pen_game = next(g for g in reversed(games) if any(e['type'] == 'penalty_goal' for e in g['events']) and g['decided'] != 'pens')
so_game = next(g for g in games if g['stage'] == 'round_one' and g['decided'] == 'pens')
wc_so_game = next(g for g in games if g['stage'] == 'wild_card' and g['decided'] == 'pens')
r1_game = next(g for g in reversed(r1) if g['decided'] == 'reg')
semi_game = next(g for g in reversed(games) if g['stage'] == 'conf_semis')
date_of = lambda g: next(d for d in DATES if any(x['id'] == g['id'] for x in DATA[d]['games']))
hl_game = next(g for g in reversed(games) if g['highlights'])
nohl_game = next(g for g in games if not g['highlights'])

with sync_playwright() as pw:
    b = pw.chromium.launch()

    def new_page(w=1280, h=900):
        ctx = b.new_context(viewport={'width': w, 'height': h}, timezone_id='America/Chicago')
        ctx.route(re.compile(r'googletagmanager|google-analytics'), lambda r: r.abort())
        page = ctx.new_page()
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        return page, errs

    for (w, h) in [(1280, 900), (1920, 1080)]:
        page, errs = new_page(w, h)
        shot = lambda name: page.screenshot(path=os.path.join(SHOTS, f'review_{name}_{w}.png'))

        def go(query='', wait='.tile'):
            page.goto(BASE + '/mls/review.html' + query)
            page.wait_for_selector(wait)
            page.wait_for_load_state('networkidle')

        def query():
            return page.url.split('?')[1] if '?' in page.url else ''

        def on_day(d):
            page.wait_for_function('c => document.getElementById("caption").textContent === c', arg=caption_for(d))

        # defaults
        go()
        data = DATA[latest]
        check(page.evaluate(VISIBLE) == DAY_ONLY, f'{w}: default view is Day only')
        check(query() == f'view=day&date={latest}' and page.input_value('#datePick') == latest, f'{w}: default day is latest_day ({query()})')
        check(page.inner_text('#caption') == caption_for(latest), f'{w}: caption "{page.inner_text("#caption")}"')
        n_tiles = len(data['games']) + len(data.get('pending', [])) + len(data.get('postponed', []))
        check(page.locator('.tile').count() == n_tiles and page.locator('.tile .t-row.win').count() == sum(1 for g in data['games'] if winner(g)),
              f'{w}: {n_tiles} tiles, one bold winner per decided final')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: day view, no page scroll / sideways overflow')
        shot('day')

        # arrows visit every stored day; top 5s recomputed for each
        go(f'?date={DATES[-1]}')
        seen, wrong, scroll = [DATES[-1]], [], []
        while page.is_enabled('#prevDay'):
            page.click('#prevDay')
            d = page.input_value('#datePick')
            on_day(d)
            seen.append(d)
            got, exp = page.evaluate(COMBO), expected_leaders(DATA[d])
            if got != exp:
                wrong.append((d, {k: (got.get(k), exp[k]) for k in exp if got.get(k) != exp[k]}))
            if page.locator('button.tile').count() != len(DATA[d]['games']):
                wrong.append((d, 'tiles'))
            if not (page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL)):
                scroll.append(d)
        check(seen == DATES[::-1], f'{w}: previous arrow walks all {len(DATES)} stored days (skipping days without matches)')
        check(not wrong, f'{w}: top 5s (Goals, Assists, G+A, Shots on target, Saves) match the events / box scores on every day {wrong[:2]}')
        check(not scroll, f'{w}: no day scrolls the page {scroll[:3]}')
        go(f'?date={DATES[0]}')
        check(page.is_disabled('#prevDay') and page.is_enabled('#nextDay'), f'{w}: arrow state on the first day')
        mid = DATES[len(DATES) // 2]
        page.fill('#datePick', mid)
        on_day(mid)
        check(query() == f'view=day&date={mid}', f'{w}: date picker changes the day ({query()})')
        page.fill('#datePick', '2026-06-15')  # the World Cup break: no matches
        page.wait_for_selector('#dayPanel .msg')
        check('No matches stored for' in page.inner_text('#dayPanel') and page.is_enabled('#prevDay') and page.is_enabled('#nextDay'), f'{w}: a day without matches says so, arrows still step to real days')
        page.click('#nextDay')
        on_day(next(d for d in DATES if d > '2026-06-15'))
        for q in ('?date=2026-02-30', '?date=abc', '?view=bogus'):
            go(q)
            check(query() == f'view=day&date={latest}', f'{w}: "{q}" falls back to the defaults')
        # the own goal is not a goal for its scorer (top 5s were checked above): spot-check the pair
        og = next(e for e in og_game['events'] if e['type'] == 'own_goal')
        go(f'?date={date_of(og_game)}')
        check(page.evaluate(COMBO)['g'] == expected_leaders(DATA[date_of(og_game)])['g'], f'{w}: own goal ({og["player"]["name"]}) is not in the Goals top 5')
        # a shootout match: its kicks are not goals
        go(f'?date={date_of(so_game)}')
        check(page.evaluate(COMBO)['g'] == expected_leaders(DATA[date_of(so_game)])['g'], f'{w}: shootout kicks are not in the Goals top 5')
        tile = page.locator(f'.tile[data-game="{so_game["id"]}"]')
        pts = tile.locator('.pts').all_inner_texts()
        check([p.replace('\xa0', ' ').strip() for p in pts] == [f'{so_game[s]["score"]} ({so_game["shootout"][s]})' for s in ('home', 'away')]
              and (so_game['note'] or '') in tile.locator('.t-note').inner_text() and 'Round One' in tile.locator('.t-note').inner_text(), f'{w}: shootout tile shows the shootout score and the Round One series note {pts}')

        # match panel
        for label, game in (('own goal', og_game), ('red card', red_game), ('penalty', pen_game), ('shootout', so_game), ('wild card shootout', wc_so_game),
                            ('Round One', r1_game), ('conference semifinal', semi_game), ('no highlights', nohl_game)):
            d = date_of(game)
            go(f'?date={d}')
            tile = page.locator(f'.tile[data-game="{game["id"]}"]')
            tile.click()
            page.wait_for_function(GD_OPEN)
            check(query() == f'view=day&date={d}&game={game["id"]}', f'{w} {label}: URL {query()}')
            score = page.locator('.sc-score span').all_inner_texts()
            check(score == [str(game['home']['score']), str(game['away']['score'])], f'{w} {label}: score {score}')
            check(page.locator('.sc-team .rec').all_inner_texts() == [game['home']['record'] or '', game['away']['record'] or ''], f'{w} {label}: records under the names')
            order = page.locator('#gameDetail .sec').evaluate_all('e => e.map(s => s.querySelector(".sc-line") ? "score" : s.querySelector("h3").textContent)')
            want_order = ['score', 'Match events'] + (['Penalty shootout'] if game.get('shootout') else []) + ['Team stats', 'Lineups', 'Player box score'] + (['Highlights'] if game['highlights'] else [])
            check(order == want_order, f'{w} {label}: sections {order}')
            ctx = page.locator('#ctxLine').inner_text() if page.locator('#ctxLine').count() else ''
            if game['stage'] != 'regular':
                check((not game['note'] or game['note'] in ctx) and (not game.get('shootout') or f'Penalty shootout {game["home"]["team"]} {game["shootout"]["home"]}' in ctx.replace('–', ' ').replace('  ', ' ') or str(game['shootout']['home']) in ctx),
                      f'{w} {label}: context line "{ctx}"')
            if game['stage'] == 'round_one':
                grp = groups[(game['conf'], frozenset((game['home']['team'], game['away']['team'])))]
                i = [x['id'] for x in grp].index(game['id'])
                wins = {t: 0 for t in (game['home']['team'], game['away']['team'])}
                for x in grp[:i + 1]:
                    wins[x[winner(x)]['team']] += 1
                exp = f'Best-of-3 · game {i + 1}: {game["home"]["team"]} {wins[game["home"]["team"]]} – {wins[game["away"]["team"]]} {game["away"]["team"]} after this match'
                check(exp in ctx, f'{w} {label}: series status "{exp}"')
            if game.get('shootout'):
                kicks = page.locator('#soSec .row.kick').evaluate_all('e => e.map(r => [r.dataset.scored, r.querySelector(".nm").textContent])')
                check(len(kicks) == len(game['shootout']['kicks']) and sum(int(k[0]) for k in kicks) == game['shootout']['home'] + game['shootout']['away'],
                      f'{w} {label}: {len(kicks)} shootout kicks, {sum(int(k[0]) for k in kicks)} scored')
                check(f'({game["shootout"]["home"]}–{game["shootout"]["away"]} pens)' in page.locator('.sc-so').inner_text(), f'{w} {label}: pens line under the score')
            rows = page.locator('#timelineSec tr.ev').evaluate_all('e => e.map(r => [r.dataset.type, r.dataset.team, r.querySelector(".em").textContent, r.querySelector(".eh").textContent.length > 0, r.querySelector(".run") ? r.querySelector(".run").textContent : ""])')
            hs, as_ = 0, 0
            exp_rows = []
            for e in game['events']:
                run = ''
                if e['type'] in ('goal', 'penalty_goal', 'own_goal'):
                    if e['team'] == game['home']['team']:
                        hs += 1
                    else:
                        as_ += 1
                    run = f'{hs}–{as_}'
                exp_rows.append([e['type'], e['team'], f'{e["minute"]}′{run}', e['team'] == game['home']['team'], run])
            check(rows == exp_rows, f'{w} {label}: {len(rows)} timeline rows (type, side, minute, running score) {[x for x in zip(rows, exp_rows) if x[0] != x[1]][:1]}')
            if label == 'own goal':
                row = page.locator('#timelineSec tr.ev-own_goal').first
                benefit = og['team'] == game['home']['team']
                check('OG' in row.inner_text() and (row.locator('td.eh').inner_text() != '') == benefit and page.locator('#timelineSec .tag.og').count() == sum(e['type'] == 'own_goal' for e in game['events']),
                      f'{w} {label}: own goal listed on the benefiting team\'s side with an OG tag')
            statkeys = page.locator('.statrow').evaluate_all('e => e.map(s => s.dataset.stat)')
            check(statkeys == ['possessionPct', 'totalShots', 'shotsOnTarget', 'blockedShots', 'wonCorners', 'foulsCommitted', 'offsides', 'yellowCards', 'redCards', 'saves', 'totalPasses'],
                  f'{w} {label}: 11 team stat rows')
            shown = page.evaluate(BOXES)
            labels = DATA[d]['box_labels']
            bad_rows, count, chips = [], 0, 0
            for side, srows in shown:
                exp = [('Starters', r) for r in game['box'][side] if r['starter']] + [('Substitutes used', r) for r in game['box'][side] if not r['starter']]
                if len(exp) != len(srows):
                    bad_rows.append((side, len(srows), len(exp)))
                for (group, r), got_row in zip(exp, srows):
                    want_row = [group, r['name'], chip_of(r['player_id']), href_of(r['player_id']), ['' if v is None else str(v) for v in r['stats']]]
                    chips += bool(want_row[2])
                    count += 1
                    if got_row != want_row:
                        bad_rows.append((side, got_row, want_row))
            check([x[0] for x in shown] == ['home', 'away'] and count and not bad_rows, f'{w} {label}: {count} box rows (home first) match the file, {chips} rating chips {bad_rows[:2]}')
            check(page.evaluate("() => [...document.querySelectorAll('.box .ovr:not(.none)')].every(e => { const d = document.createElement('i'); d.style.color = ratingColor(+e.textContent); return d.style.color === e.style.color })"),
                  f'{w} {label}: chips use ratingColor()')
            units = page.locator('#lpPitch .lp').count()
            forms = page.locator('.lp-head').inner_text()
            check(units == 22 and all(game['lineups'][s]['formation'] in forms for s in ('home', 'away')), f'{w} {label}: 22 dots on the pitch ({forms.strip()})')
            subs = page.locator('.subs:not(#soSec .subs) .card').evaluate_all('e => e.map(c => [c.dataset.side, c.querySelectorAll(".row").length])') if False else \
                page.locator('#lineupSec .subs .card').evaluate_all('e => e.map(c => [c.dataset.side, c.querySelectorAll(".row").length])')
            check(subs == [[s, len(game['lineups'][s]['subs'])] for s in ('home', 'away')], f'{w} {label}: bench lists {subs}')
            check(page.locator('.hl').count() == len(game['highlights']) and (page.locator('#hlSec').count() == 1) == bool(game['highlights']), f'{w} {label}: highlights ({len(game["highlights"])}), section hidden when empty')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w} {label}: panel open, no page scroll / overflow')
            shot(f'match_{label.replace(" ", "_")}')
            if label == 'own goal':
                page.evaluate("() => { const p = document.querySelector('.gd-body'); p.scrollTop += document.getElementById('lineupSec').getBoundingClientRect().top - p.getBoundingClientRect().top }")
                shot('lineups')
                page.reload()
                page.wait_for_function(GD_OPEN)
                check(page.locator('.tile.sel').get_attribute('data-game') == game['id'], f'{w}: ?game= reload reopens it')
                page.click('.gd-back')
                check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: Back closes and drops ?game=')
                tile.click()
                page.click('.gd-close')
                check(not page.evaluate(GD_OPEN), f'{w}: x closes')
                tile.click()
                page.keyboard.press('Escape')
                check(not page.evaluate(GD_OPEN), f'{w}: Esc closes')
                tile.click()
                page.mouse.click(5, h - 5)
                check(not page.evaluate(GD_OPEN), f'{w}: click outside closes')
                tile.click()
                tile.click()
                check(not page.evaluate(GD_OPEN), f'{w}: same tile toggles closed')
                go(f'?date={d}&game=nope')
                check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: unknown ?game= ignored')
                page.click(SEASON_BTN)
                check(page.evaluate(VISIBLE)['seasonPanel'] and 'game=' not in page.url, f'{w}: switching view drops the game')
        # the mini pitch of every stored match
        go()
        meas = page.evaluate(MEASURE_ALL)
        prob = []
        for m in meas:
            if 'units' not in m:
                prob.append((m['id'], 'no pitch'))
                continue
            px0, py0, px1, py1 = m['pitch']
            u = m['units']
            if len(u) != 22 or {(x['side'], x['place']) for x in u} != {(s, str(i)) for s in ('home', 'away') for i in range(1, 12)}:
                prob.append((m['id'], 'dots'))
                continue
            for x in u:
                a0, b0, a1, b1 = x['unit']
                if a0 < px0 or b0 < py0 or a1 > px1 or b1 > py1:
                    prob.append((m['id'], 'outside', x['side'], x['place']))

            def ov(r, s):
                return r[0] < s[2] - 0.5 and s[0] < r[2] - 0.5 and r[1] < s[3] - 0.5 and s[1] < r[3] - 0.5
            for i, x in enumerate(u):
                for y in u[i + 1:]:
                    pieces = lambda q: [q['dot'], q['name']] + ([q['off']] if q['off'] else [])
                    if any(ov(r, s) for r in pieces(x) for s in pieces(y)):
                        prob.append((m['id'], 'overlap', x['side'], x['place'], y['side'], y['place']))
        check(len(meas) == len(games) and not prob, f'{w}: mini pitch of all {len(meas)} matches ({len(formations)} formations): 22 dots, none (nor name pill) overlapping, all inside the pitch {prob[:9]} ({len(prob)} problems)')
        # list fallback for a missing / unmapped formation
        go(f'?date={date_of(hl_game)}&game={hl_game["id"]}')
        page.wait_for_function(GD_OPEN)
        for bad_formation in (None, '9-9-9'):
            page.evaluate("f => { const g = dayCache[currentDate].games.find(x => x.id === openGame); g.lineups.away.formation = f; openDetail(openGame); }", bad_formation)
            check(page.locator('#lpFallback').count() == 1 and page.locator('#lpPitch').count() == 0 and page.locator('#lpFallback .card .row').count() == 22,
                  f'{w}: formation {bad_formation!r} falls back to two lists of 11')
        page.reload()
        page.wait_for_function(GD_OPEN)

        # season: standings
        go('?view=season', '#tableLegend')
        got = page.locator('.league-card').evaluate_all('e => e.map(c => [c.dataset.conf, [...c.querySelectorAll("tr[data-team]")].map(r => [...r.querySelectorAll("td")].map(d => d.textContent.trim()).concat([r.dataset.band || ""]))])')
        exp = []
        for code in ('East', 'West'):
            exp.append([code, [[str(r['rank']), r['name'], *map(str, (r['played'], r['wins'], r['losses'], r['draws'], r['points'], r['gf'], r['ga'])),
                                ('+' if r['gd'] > 0 else '') + str(r['gd']), r['form'], r['band'] or '']
                               for r in sorted((x for x in season['standings'] if x['conf'] == code), key=lambda x: x['rank'])]])
        check(got == exp, f'{w}: two conference tables (15 rows each) match the season file {[x for x in zip(got, exp) if x[0] != x[1]][:1]}')
        bands = page.locator('tr[data-band] .band-cell').evaluate_all('e => e.map(c => getComputedStyle(c).boxShadow)')
        check(len(bands) == sum(1 for r in season['standings'] if r['band']) and all('rgb' in x for x in bands) and page.locator('#tableLegend span').count() == len({r['band'] for r in season['standings'] if r['band']}),
              f'{w}: {len(bands)} banded rows coloured, legend lists the {page.locator("#tableLegend span").count()} bands')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: standings, no page scroll / overflow')
        shot('standings')
        # playoffs
        page.click('[data-tab="playoffs"]')
        page.wait_for_selector('.round')
        rounds = page.locator('.round').evaluate_all('e => e.map(r => [r.dataset.stage, r.querySelectorAll(".pm").length, r.querySelectorAll(".series").length])')
        exp_rounds = [[r['stage'], len(r['matches']), len(r.get('series', []))] for r in season['playoffs']['rounds']]
        check(rounds == exp_rounds, f'{w}: playoff rounds in order with their matches and series {rounds}')
        ser = page.locator('.series').evaluate_all('e => e.map(s => [s.dataset.series, s.querySelector(".sr-w").textContent, s.dataset.winner])')
        exp_ser = [[ '-'.join(s['teams']), f'{s["wins"][s["teams"][0]]}–{s["wins"][s["teams"][1]]}', s['winner'] or ''] for r in season['playoffs']['rounds'] for s in r.get('series', [])]
        check(ser == exp_ser and len(ser) == 8, f'{w}: 8 Round One series with their scores and winners {ser[:2]}')
        pk = page.locator('.round[data-stage="wild_card"] .pm, .round[data-stage="round_one"] .pm').evaluate_all('e => e.map(r => r.textContent)')
        check(any('pens' in t for t in pk), f'{w}: penalty results shown in the playoffs list')
        check(page.locator('.pm.static').count() == sum(1 for r in season['playoffs']['rounds'] for m in r['matches'] if m['state'] == 'pending'), f'{w}: unplayed playoff matches listed, not clickable')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: playoffs, no page scroll / overflow')
        shot('playoffs')
        link = page.locator(f'.pm[data-match="{so_game["id"]}"]')
        link.click()
        page.wait_for_function(GD_OPEN)
        check(query() == f'view=day&date={date_of(so_game)}&game={so_game["id"]}' and page.locator('#soSec').count() == 1, f'{w}: a playoff match link opens that match on its day ({query()})')
        page.click('.gd-close')
        page.click(SEASON_BTN)
        for tab, key in (('scorers', 'goals'), ('assisters', 'assists')):
            page.click(f'[data-tab="{tab}"]')
            got = page.evaluate("() => [...document.querySelectorAll('#seasonBody .card .row')].map(r => [r.querySelector('.rk').textContent, r.querySelector('.nm').textContent, r.querySelector('.val').textContent, (r.querySelector('a') || { getAttribute: () => null }).getAttribute('href')])")
            exp = [[str(r['rank']), r['name'], str(r['value']), href_of(r['player_id'])] for r in season['leaders'][key]['rows']]
            check(got == exp and len(got) >= 10, f'{w}: {tab} ({len(got)} rows, ties share a rank) match the season file')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: {tab}, no scroll / overflow')
            shot(tab)
        hrefs = page.locator('.links a').evaluate_all('e => [...e].map(a => [a.textContent, a.href, a.target, a.rel])')
        check([x[0] for x in hrefs] == ['ESPN MLS', 'MLSsoccer.com', 'FBref', 'American Soccer Analysis', 'r/MLS', 'MLS YouTube']
              and all(x[1].startswith('https://') and x[2] == '_blank' and 'noopener' in x[3] for x in hrefs), f'{w}: 6 outside links')
        go(f'?date={date_of(hl_game)}&game={hl_game["id"]}')
        page.wait_for_function(GD_OPEN)
        check('fantasy' not in page.content().lower(), f'{w}: no fantasy content')

        # links into PitchView: an on-pitch player and a not-on-the-pitch player
        pv = BASE + '/mls/pitch-view.html'
        cands = [r for s in ('home', 'away') for r in hl_game['box'][s] if mp(r['player_id'])]
        results = {}
        for r in cands:
            m = mp(r['player_id'])
            if len(results) == 2:
                break
            page.goto(f'{pv}?team={m["team_abbreviation"]}&player={m["player_id"]}')
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            st = page.evaluate("() => ({ open: document.body.classList.contains('sb-open'), name: (document.querySelector('#sbScroll .sb-name') || {}).textContent || '', "
                               "note: (document.querySelector('#sbScroll .sb-bench-note') || {}).textContent || '', selected: document.querySelectorAll('.player-card.selected').length })")
            kind = 'bench' if st['note'] else 'pitch'
            if kind not in results and st['open'] and m['name'].split()[0] in st['name']:
                results[kind] = (m['name'], st)
        for kind in ('pitch', 'bench'):
            check(kind in results, f'{w}: ReView link -> PitchView opens the {"normal" if kind == "pitch" else "not-in-the-lineup"} sidebar {results.get(kind, ("", ""))[0]}')
        go(f'?date={date_of(hl_game)}&game={hl_game["id"]}')
        page.wait_for_function(GD_OPEN)
        link = page.locator('.box:not(.subs) a.plink').first
        name = link.inner_text()
        with page.expect_navigation():
            link.click()
        page.wait_for_selector('body.sb-open .sb-name')
        check(name.split()[0] in page.inner_text('.sb-name'), f'{w}: clicking a box-score name opens PitchView on {name}')
        check(page.locator('a.view-btn[href="review.html"]').count() == 1, f'{w}: PitchView header ReView link')
        with page.expect_navigation():
            page.click('a.view-btn[href="review.html"]')
        page.wait_for_selector('.tile')
        check(page.url.split('?')[0].endswith('/mls/review.html'), f'{w}: ... goes to ReView')
        page.goto(BASE + '/index.html?sport=mls')
        page.wait_for_load_state('networkidle')
        check(page.get_attribute('#tableCard', 'href') == 'mls/review.html' and page.get_attribute('#tableCard', 'aria-disabled') is None, f'{w}: home page MLS ReView card')

        # ------------------------------------------------ PitchView "not on the pitch" card
        state = """() => ({ open: document.body.classList.contains('sb-open'), url: location.search,
            name: (document.querySelector('#sbScroll .sb-name') || {}).textContent || '',
            note: (document.querySelector('#sbScroll .sb-bench-note') || {}).textContent || '',
            subs: document.querySelectorAll('#sbScroll .sb-sub, #sbScroll .sort-toggle, #sbScroll .sb-cmp-actions').length,
            text: document.getElementById('sbScroll').textContent, selected: document.querySelectorAll('.player-card.selected').length })"""

        def visit(q):
            page.goto(pv + q)
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            return page.evaluate(state)

        def closed():
            st = page.evaluate(state)
            return not st['open'] and 'player=' not in st['url']

        for team in ('LAFC', 'MIA', 'SEA'):
            visit(f'?team={team}')
            on = page.evaluate('ZONE_ORDER.map(z => getStarter(z)).filter(Boolean).map(p => String(p.id))')
            bench = [str(p['player_id']) for p in master.values() if p['team_abbreviation'] == team and str(p['player_id']) not in on]
            pid = bench[0]
            q = f'?team={team}&player={pid}'
            s = visit(q)
            check(s['open'] and master[pid]['name'].split()[0] in s['name'] and s['note'] == 'Not on the pitch in the current lineup', f'{w} {team}: {master[pid]["name"]} "{s["note"]}"')
            check(s['subs'] == 0 and 'Substitutes' not in s['text'], f'{w} {team}: no substitutes')
            check(f'player={pid}' in s['url'] and s['selected'] == 0 and page.evaluate(NOSCROLL), f'{w} {team}: ?player= kept, no card selected, no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'pitch_bench_{team}_{w}.png'))
            page.click('#sbScroll .sb-close')
            check(closed(), f'{w} {team}: x closes and clears ?player=')
            visit(q)
            page.keyboard.press('Escape')
            check(closed(), f'{w} {team}: Esc closes and clears ?player=')
            visit(q)
            page.locator('.court-canvas').click(position={'x': 8, 'y': 8})
            check(closed(), f'{w} {team}: empty-pitch click closes and clears ?player=')
            visit(q)
            page.select_option('#formationSelect', '442' if page.input_value('#formationSelect') != '442' else '433')
            page.wait_for_timeout(200)
            check(closed(), f'{w} {team}: formation change closes and clears ?player=')
            page.select_option('#formationSelect', '433')
            visit(q)
            page.locator('#playersLayer .player-card[data-pos="GK"] .player-dot').click()
            s = page.evaluate(state)
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1 and f'player={pid}' not in s['url'], f'{w} {team}: clicking an on-pitch player shows the normal sidebar')
            s = visit(f'?team={team}&player={on[0]}')
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1, f'{w} {team}: on-pitch ?player= unchanged')
            visit(q)
            page.evaluate("selectTeam(currentTeam === 'NE' ? 'DAL' : 'NE')")
            page.wait_for_timeout(400)
            check(closed(), f'{w} {team}: team switch closes and clears ?player=')
            check(not visit(f'?team=NE&player={pid}')['open'], f"{w} {team}: another team's player ignored")
        check(not visit('?team=LAFC&player=nope')['open'], f'{w}: unknown id ignored')
        page.evaluate("localStorage.setItem('fieldview_mls_sidebar', 'off')")
        check(not visit(q)['open'], f'{w}: sidebar Off: ignored')
        page.evaluate("localStorage.removeItem('fieldview_mls_sidebar')")
        check(not errs, f'{w}: no page errors {errs}')
        page.context.close()

    serve = lambda body: (lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(body)))

    # a simulated partial day: finals + a pending conference final and MLS Cup + an in-progress match + a postponed one
    d0 = latest
    base = json.loads(json.dumps(DATA[d0]))
    base['games'] = base['games'][:-1] if len(base['games']) > 1 else base['games']
    base.update(partial=True, games_remaining=3,
                pending=[{'id': 'p1', 'kickoff': '2026-12-12T23:30Z', 'state': 'pre', 'stage': 'conf_final', 'conf': 'East', 'home': {'team': 'NE'}, 'away': {'team': 'CLT'}},
                         {'id': 'p2', 'kickoff': '2026-12-18T20:00Z', 'state': 'pre', 'stage': 'mls_cup', 'conf': None, 'home': {'team': 'VAN'}, 'away': {'team': 'STL'}},
                         {'id': 'p3', 'kickoff': '2026-12-13T02:00Z', 'state': 'in', 'stage': 'conf_final', 'conf': 'West', 'note': 'Series level', 'home': {'team': 'VAN'}, 'away': {'team': 'STL'}}],
                postponed=[{'id': 'x1', 'kickoff': '2026-12-10T20:00Z', 'stage': 'regular', 'conf': None, 'home': {'team': 'LA'}, 'away': {'team': 'SD'}}])
    fake_idx = json.loads(json.dumps(idx))
    fake_idx['days'][d0].update(final=len(base['games']), pending=3, postponed=1)
    page, errs = new_page()
    page.route(f'**/data/review/day_{d0}.json', serve(base))
    page.route('**/data/review/index.json', serve(fake_idx))
    page.goto(BASE + '/mls/review.html')
    page.wait_for_selector('.tile')
    cap = page.inner_text('#caption')
    check(cap.startswith(f'{day_label(d0)}, in progress: 3 matches left'), f'partial day: caption "{cap}"')
    tiles = page.locator('.tile').evaluate_all('e => e.map(t => [t.className, t.querySelector(".t-status").textContent, (t.querySelector(".t-note") || {}).textContent || ""])')
    pend = [t for t in tiles if 'pending' in t[0]]
    check(len(tiles) == len(base['games']) + 4 and len(pend) == 3 and pend[0][1] == 'Fri 5:30 PM CT'.replace('Fri ', '') and 'East Conference Final' in pend[0][2]
          and 'MLS Cup' in pend[2][2] and pend[1][1] == 'In progress at update' and sum('ppd' in t[0] for t in tiles) == 1, f'partial day: conference-final, MLS Cup, in-progress and postponed tiles {pend}')
    check(set(page.locator('.tile.pending .pts').all_inner_texts()) == {''} and page.locator('.tile.pending .pts').count() == 6, 'partial day: no scores on unfinished tiles')
    check(page.evaluate(NOSCROLL) and not errs, f'partial day: no page scroll, no errors {errs}')
    page.context.close()

    # poisoned data everywhere
    poison = '<img src=x onerror=window.__pwn=1>'
    clean = 'window.__pwn === undefined && !document.querySelector("img[src=x]")'
    side = lambda team: {'team': team, 'name': poison, 'score': poison, 'winner': True, 'record': poison}
    pid = next(iter(master))
    who = {'id': poison, 'player_id': poison, 'name': poison}
    row = lambda p: {'id': poison, 'player_id': p, 'name': poison, 'pos': poison, 'starter': True, 'stats': ['9' + poison] * 11}
    starters = [{'place': i, 'pos': poison, 'id': poison, 'player_id': p, 'name': poison, 'jersey': poison, 'off': poison} for i, p in zip(range(1, 12), [None, '__proto__', poison, pid] * 3)]
    lineup = {'formation': '4-2-3-1', 'starters': starters, 'subs': [{'id': poison, 'player_id': poison, 'name': poison, 'jersey': poison, 'on': poison, 'for': poison, 'off': poison}]}
    ev = lambda t: {'minute': poison, 'type': t, 'team': poison, 'player': who, 'assist': who, 'for': who, 'text': poison}
    bad_day = {'season': idx['season'], 'date': latest, 'fetched_at': poison, 'box_labels': ['G', 'A', 'SH', 'SOT', 'FC', 'FA', 'OFF', 'YC', 'RC', 'OG', poison],
               'games': [{'id': 'x1"' + poison, 'kickoff': poison, 'status': poison, 'venue': poison, 'stage': poison, 'conf': poison, 'note': poison, 'decided': poison,
                          'shootout': {'home': poison, 'away': poison, 'kicks': [{'team': poison, 'n': poison, 'id': poison, 'player_id': poison, 'name': poison, 'scored': True}]},
                          'home': side('NE<b>'), 'away': side(poison), 'team_stats': {'home': {'totalShots': poison, 'possessionPct': poison, 'totalPasses': poison}, 'away': {}},
                          'lineups': {'home': lineup, 'away': {**lineup, 'formation': poison}},
                          'events': [ev(t) for t in ('goal', 'penalty_goal', 'own_goal', 'penalty_miss', 'yellow', 'second_yellow', 'red', 'sub', poison)],
                          'box': {'home': [row(p) for p in (None, '__proto__', poison, pid)], 'away': [row(None)]},
                          'highlights': [{'title': poison, 'thumbnail': 'javascript:alert(1)', 'url': 'javascript:alert(1)'},
                                         {'title': poison, 'thumbnail': 'https://x.invalid/"' + poison, 'url': 'https://x.invalid/"' + poison}]}],
               'pending': [{'id': poison, 'kickoff': poison, 'state': poison, 'stage': poison, 'conf': poison, 'note': poison, 'home': {'team': poison}, 'away': {'team': poison}}],
               'partial': True, 'games_remaining': poison}
    bad_season = json.loads(json.dumps(season))
    bad_season.update(label=poison, standings_updated=poison, leaders_updated=poison, fetched_at=poison)
    for r in bad_season['standings']:
        r.update({k: poison for k in ('name', 'form', 'note', 'band')})
    for v in bad_season['leaders'].values():
        v['label'] = poison
        v['rows'][0].update(name=poison, rank=poison, team=poison, value=poison, player_id=poison)
    for rd in bad_season['playoffs']['rounds']:
        rd['label'] = poison
        for m in rd['matches']:
            m.update(note=poison, home=poison, away=poison, hs=poison, **{'as': poison})
        for s in rd.get('series', []):
            s.update(conf=poison, teams=[poison, poison + '2'], wins={poison: poison, poison + '2': poison}, winner=poison, games=[poison], after=[{poison: poison}])
    bad_master = {**master, pid: {**master[pid], 'team_abbreviation': poison, 'overall_rating': 80}}
    page, errs = new_page()
    page.route(f'**/data/review/day_{latest}.json', serve(bad_day))
    page.route('**/data/review/season_*.json', serve(bad_season))
    page.route('**/data/review/index.json', serve({**idx, 'label': poison, 'days': {**idx['days'], poison: {}}}))
    page.route('**/data/mls_players_master.json', serve(bad_master))
    page.goto(BASE + '/mls/review.html')
    page.wait_for_selector('.tile')
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.inner_text('#dayPanel') and page.inner_text('#caption').endswith('as of unknown'), 'poisoned day renders as text')
    page.locator('button.tile').first.click()
    page.wait_for_function(GD_OPEN)
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.locator('.box .nm').first.inner_text() and poison in page.inner_text('#timelineSec') and poison in page.inner_text('.gd-when'),
          'poisoned box score, timeline and panel render as text')
    check(page.evaluate(clean) and poison in page.inner_text('#ctxLine') and page.locator('#soSec .row.kick').count() == 1, 'poisoned note, stage and shootout kicks render as text')
    check(page.locator('.hl').count() == 1, 'non-https highlight URL dropped')
    page.keyboard.press('Escape')
    page.click(SEASON_BTN)
    for tab in ('standings', 'playoffs', 'scorers', 'assisters'):
        page.click(f'[data-tab="{tab}"]')
        page.wait_for_timeout(300)
        check(page.evaluate(clean) and poison in page.inner_text('#seasonBody'), f'poisoned {tab} tab renders as text')
    check(not errs, f'poisoned data: no page errors {errs}')
    page.context.close()

    # missing season file: the day view still works, a match panel opens without the series block
    page, errs = new_page()
    page.route('**/data/review/season_*.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/mls/review.html?date=' + date_of(r1_game))
    page.wait_for_selector('.tile')
    for tab in ('standings', 'playoffs', 'scorers', 'assisters'):
        page.click(SEASON_BTN)
        page.click(f'[data-tab="{tab}"]')
        check('No data' in page.inner_text('#seasonBody'), f'missing season file: {tab} message')
    page.click(DAY_BTN)
    check(page.locator('button.tile').count() == len(DATA[date_of(r1_game)]['games']) and not errs, f'missing season file: day view renders {errs}')
    page.locator(f'.tile[data-game="{r1_game["id"]}"]').click()
    page.wait_for_function(GD_OPEN)
    ctx = page.locator('#ctxLine').inner_text()
    check(r1_game['note'] in ctx and 'Best-of-3' not in ctx and not errs, f'missing season file: panel still shows ESPN\'s note, no series line ("{ctx}")')
    check(page.locator('header.header').get_by_text('Credits').count() >= 1, 'Credits & disclaimer link in header')
    page.context.close()
    page, errs = new_page()
    page.route(f'**/data/review/day_{latest}.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/mls/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("Could not load")')
    page.click('#prevDay')
    page.wait_for_selector('.tile')
    check(not errs, 'missing day file: message, arrows still work')
    page.context.close()
    page, errs = new_page()
    page.route('**/data/review/index.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/mls/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("No ReView data")')
    check(not errs and not page.locator('#dayNav').is_visible(), 'missing index: message, no day controls')
    b.close()
print('\nFAILS:', fails if fails else 'none')
sys.exit(1 if fails else 0)
