"""Playwright check for nhl/review.html and IceView's "not on the ice" card. Real data, 1280x900 and 1920x1080.
Run from the repo root with `python -m http.server 8765` up (or pass a base URL, e.g. https://fieldviewsports.com:
the expected values come from the local data files, so they must match what is deployed).

Data: box-score goals = score minus the shootout goal, linescores add up, scoring[] has one play per goal, no shootout
goal in scoring[] or the box, records = a W-L-OTL tally of the stored finals as of each game, standings = a tally of
every stored final, the playoff picture recomputed from the standings, index matches the day files, the two Elias
Petterssons (VAN) map to different player_ids.
ReView: defaults, ?view= ?date= ?game= round trips, arrows over every stored day with the day's top 5s recomputed
independently (G, A, PTS, SOG, Saves; an SO day included), game panel (SO game: linescore 1 2 3 OT SO, shootout line,
scoring summary, box score Forwards / Defense / Goalies with rating chips, team stats, highlights; every close path;
reload via ?game=), links into IceView for an on-ice player and a not-in-the-lineup player, standings / picture /
leaders against the season file, no page scroll / sideways overflow, poisoned strings, missing season / day / index.
IceView: ?player= for a player not on the ice (3 teams), close paths, switching to an on-ice player, ignored cases.
Google Analytics requests are blocked. Screenshots go to nhl/tests/screens/ (gitignored).
Usage: fieldview_env\\Scripts\\python.exe nhl/tests/check_review_nhl.py [base_url]
"""
import glob, json, os, re, sys
from datetime import date, datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8765').rstrip('/')
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'screens')
os.makedirs(SHOTS, exist_ok=True)
fails = []


def check(c, m):
    print(('PASS ' if c else 'FAIL ') + m)
    if not c:
        fails.append(m)


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


idx = load('nhl/data/review/index.json')
season = load(f'nhl/data/review/season_{idx["season"]}.json')
master = load('nhl/data/nhl_players_master.json')
DATES = sorted(idx['days'])
DAYS = {d: load(f'nhl/data/review/day_{d}.json') for d in DATES}
latest = idx['latest_day']

NOSCROLL = ('document.documentElement.scrollHeight <= innerHeight && document.body.scrollHeight <= innerHeight'
            ' && document.documentElement.scrollWidth <= innerWidth && document.body.scrollWidth <= innerWidth')
NOHSCROLL = ('[...document.querySelectorAll("#dayPanel, #seasonBody, #gameDetail, .gd-body, .score-wrap")]'
             '.every(e => e.scrollWidth <= e.clientWidth + 1)')
GD_OPEN = 'document.body.classList.contains("game-open")'
DAY_BTN, SEASON_BTN = '#viewSeg [data-view="day"]', '#viewSeg [data-view="season"]'
VISIBLE = ('() => Object.fromEntries(["dayPanel", "seasonPanel", "dayNav", "caption"].map(id => '
           '[id, document.getElementById(id).getClientRects().length > 0]))')
DAY_ONLY = {'dayPanel': True, 'seasonPanel': False, 'dayNav': True, 'caption': True}
CATS = [('g', 'skaters', ['G']), ('a', 'skaters', ['A']), ('pts', 'skaters', ['G', 'A']), ('sog', 'skaters', ['S']), ('sv', 'goalies', ['SV'])]
COMBO = """() => Object.fromEntries([...document.querySelectorAll('.combo .card')].map(c => [c.dataset.cat,
    [...c.querySelectorAll('.row')].map(r => [r.querySelector('.nm').textContent, +r.querySelector('.val').textContent])]))"""
# every box table as shown: [side, [[group, name, chip, href, [cells]]]]
BOXES = """() => [...document.querySelectorAll('.box .card')].map(c => { const rows = [];
    for (const t of c.querySelectorAll('table')) { let group = null;
      for (const tr of [...t.querySelectorAll('tr')].slice(1)) {
        if (tr.classList.contains('grp')) { group = tr.textContent; continue; }
        rows.push([group, tr.querySelector('.nm').textContent, tr.querySelector('.ovr').textContent,
          (tr.querySelector('a.plink') || { getAttribute: () => null }).getAttribute('href'),
          [...tr.querySelectorAll('td')].slice(1).map(e => e.textContent)]); } }
    return [c.dataset.side, rows]; })"""
SKATER_COLS = ['G', 'A', '+/-', 'S', 'SM', 'BS', 'HT', 'TK', 'GV', 'PIM', 'FW', 'FL', 'FO%', 'SHFT', 'PPTOI', 'SHTOI', 'TOI']
GOALIE_COLS = ['SA', 'GA', 'SV', 'SV%', 'ESSV', 'PPSV', 'SHSV', 'SOS', 'SOSA', 'TOI', 'PIM']


def long_date(d):
    x = date.fromisoformat(d)
    return f'{x:%a}, {x:%b} {x.day}, {x.year}'


def as_of(stamp):
    x = datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(ZoneInfo('America/Chicago'))
    return f'{x:%b} {x.day}, {x.year}'


def caption_for(d):
    data = DAYS[d]
    left = data.get('games_remaining')
    mid = f', in progress: {left} game{"" if left == 1 else "s"} left' if data.get('partial') else ''
    return f'{long_date(d)}{mid}, as of {as_of(data["fetched_at"])}'


def rows_of(g, side, kind):
    b = g['box'][side]
    return b['goalies'] if kind == 'goalies' else b['forwards'] + b['defense']


def expected_leaders(data):
    """Independent of the page: top 5 per category over every box row of the day; ties alphabetical."""
    out = {}
    for key, kind, cols in CATS:
        rows = []
        if data['games']:
            ix = [data['box_labels'][kind].index(c) for c in cols]
            for g in data['games']:
                for side in ('home', 'away'):
                    for r in rows_of(g, side, kind):
                        v = sum(int(r['stats'][i]) for i in ix if r['stats'][i].lstrip('-').isdigit())
                        if v > 0:
                            rows.append((r['name'], v))
                    if kind == 'skaters':  # goalie goals / assists live only in the scoring plays
                        for r in g['box'][side]['goalies']:
                            v = (sum(1 for s in g['scoring'] if (s['scorer'] or {}).get('id') == r['id']) if 'G' in cols else 0) \
                                + (sum(1 for s in g['scoring'] if any(a['id'] == r['id'] for a in s['assists'])) if 'A' in cols else 0)
                            if v > 0:
                                rows.append((r['name'], v))
        rows.sort(key=lambda t: (-t[1], t[0].casefold()))
        out[key] = [list(t) for t in rows[:5]]
    return out


def mp(pid):
    return master.get(str(pid)) if pid is not None else None


def href_of(pid):
    m = mp(pid)
    return f'ice-view.html?team={m["team_abbr"]}&player={m["player_id"]}' if m else None


def chip_of(pid):
    m = mp(pid)
    return str(round(m['overall_rating'])) if m and m.get('overall_rating') is not None else ''


def rank_key(r):
    return (-r['points'], -r['points_pct'], -r['rw'], -r['row'], -r['wins'], -r['diff'], r['team'])


# ------------------------------------------------------------ data
games = [(d, g) for d in DATES for g in DAYS[d]['games']]
bad, so_bad = [], []
for d, g in games:
    gi = DAYS[d]['box_labels']['skaters'].index('G')
    for side in ('home', 'away'):
        t = g[side]
        keepers = {r['id'] for r in g['box'][side]['goalies']}
        goals = sum(int(r['stats'][gi]) for r in rows_of(g, side, 'skaters')) \
            + sum(1 for s in g['scoring'] if s['team'] == t['team'] and (s['scorer'] or {}).get('id') in keepers)
        expect = t['score'] - (1 if g['decided'] == 'so' and t['winner'] else 0)
        plays = sum(1 for s in g['scoring'] if s['team'] == t['team'])
        if goals != expect or plays != expect or sum(t['linescore']) != t['score']:
            bad.append((d, g['id'], side, goals, plays, t['score'], g['decided']))
    if g['decided'] == 'so':
        if not (g['shootout'] and all(s['period'] <= 4 for s in g['scoring']) and len(g['home']['linescore']) == 5):
            so_bad.append(g['id'])
    elif g['shootout']:
        so_bad.append(g['id'])
decided = {k: sum(1 for _, g in games if g['decided'] == k) for k in ('reg', 'ot', 'so')}
check(not bad, f'data: {len(games)} games ({decided}): box goals (+ goalie goals from scoring) = score minus the SO goal, one scoring play per goal, linescores add up {bad[:4]}')
check(not so_bad and decided['so'] > 0, f'data: shootout goals only in shootout[], SO linescores have 5 entries {so_bad[:4]}')
check(all(idx['days'][d] == {'final': len(DAYS[d]['games']), 'pending': len(DAYS[d].get('pending', [])),
                             'postponed': len(DAYS[d].get('postponed', []))} for d in DATES), f'data: index matches {len(DATES)} day files')
check(sorted(os.path.basename(f)[4:-5] for f in glob.glob('nhl/data/review/day_*.json')) == DATES, 'data: no unindexed day file')
# records: ESPN's record on each game = our W-L-OTL tally through that game
tally, rec_bad = {}, []
for _, g in sorted(games, key=lambda x: (x[1]['start'], x[1]['id'])):
    for side in ('home', 'away'):
        t = g[side]
        w, l, o = tally.get(t['team'], (0, 0, 0))
        if t['winner']:
            w += 1
        elif g['decided'] == 'reg':
            l += 1
        else:
            o += 1
        tally[t['team']] = (w, l, o)
        if t['record'] != f'{w}-{l}-{o}':
            rec_bad.append((g['id'], t['team'], t['record'], f'{w}-{l}-{o}'))
# ESPN serves records as of each game; one game (LAK @ SJS, 2026-10-03) carries the pre-game records (checked 2026-12-11)
KNOWN_STALE = {'401892441'}
rec_new = [x for x in rec_bad if x[0] not in KNOWN_STALE]
check(not rec_new, f'data: stored records equal a W-L-OTL tally through each game ({len(rec_bad)} differ, all known: {not rec_new}) {rec_new[:4]}')
off = [(r['team'], (r['wins'], r['losses'], r['otl']), tally.get(r['team'])) for r in season['standings'] if tally.get(r['team']) != (r['wins'], r['losses'], r['otl'])]
check(len(season['standings']) == 32 and not off, f'data: standings W-L-OTL equal a tally of the stored finals {off[:4]}')
for c in ('East', 'West'):
    table = sorted((r for r in season['standings'] if r['conference'] == c), key=rank_key)
    divs = sorted({r['division'] for r in table})
    leaders = {dv: [r['team'] for r in table if r['division'] == dv][:3] for dv in divs}
    rest = [r['team'] for r in table if r['team'] not in {t for v in leaders.values() for t in v}]
    check(season['picture'][c] == {'seeded_by': 'computed', 'divisions': leaders, 'wild_card': rest[:2], 'hunt': rest[2:6]},
          f'data: {c} picture = top 3 per division + 2 wild cards by points, P%, RW, ROW, W, diff')
pett = {}
for _, g in games:
    for side in ('home', 'away'):
        for r in rows_of(g, side, 'skaters'):
            if 'Pettersson' in r['name'] and g[side]['team'] == 'VAN':
                pett.setdefault((r['name'], r['pos']), set()).add(r['player_id'])
want = {pid: (m['position_code']) for pid, m in master.items() if m['name'] == 'Elias Pettersson'}
ok = len(pett) == 2 and all(len(v) == 1 and None not in v for v in pett.values()) and len({next(iter(v)) for v in pett.values()}) == 2 \
    and all(want.get(str(next(iter(v)))) == ('D' if pos == 'D' else 'C') for (n, pos), v in pett.items())
check(ok, f'data: the two VAN Elias Petterssons map to different player_ids by position {pett}')
mapped = sum(1 for _, g in games for s in ('home', 'away') for k in ('forwards', 'defense', 'goalies') for r in g['box'][s][k] if r['player_id'] is not None)
total = sum(1 for _, g in games for s in ('home', 'away') for k in ('forwards', 'defense', 'goalies') for r in g['box'][s][k])
print(f'     box rows mapped to player_id: {mapped}/{total} ({100 * mapped / total:.1f}%)')

so_day, so_game = next((d, g) for d, g in reversed(games) if g['decided'] == 'so')
note_day, note_game = next(((d, g) for d, g in games if g.get('note')), (None, None))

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
            page.goto(BASE + '/nhl/review.html' + query)
            page.wait_for_selector(wait)
            page.wait_for_load_state('networkidle')

        def query():
            return page.url.split('?')[1] if '?' in page.url else ''

        def on_day(d):
            page.wait_for_function('c => document.getElementById("caption").textContent === c', arg=caption_for(d))

        # defaults
        go()
        data = DAYS[latest]
        check(page.evaluate(VISIBLE) == DAY_ONLY, f'{w}: default view is Day only')
        check(query() == f'view=day&date={latest}' and page.input_value('#datePick') == latest, f'{w}: default day is latest_day ({query()})')
        check(page.inner_text('#caption') == caption_for(latest), f'{w}: caption "{page.inner_text("#caption")}"')
        n = len(data['games']) + len(data.get('pending', [])) + len(data.get('postponed', []))
        check(page.locator('.tile').count() == n and page.locator('.tile .t-row.win').count() == len(data['games']), f'{w}: {n} tiles, one bold winner per final')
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
            got, exp = page.evaluate(COMBO), expected_leaders(DAYS[d])
            if got != exp:
                wrong.append((d, {k: (got.get(k), exp[k]) for k in exp if got.get(k) != exp[k]}))
            if page.locator('button.tile').count() != len(DAYS[d]['games']):
                wrong.append((d, 'tiles'))
            if not (page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL)):
                scroll.append(d)
        check(seen == DATES[::-1], f'{w}: previous arrow walks all {len(DATES)} stored days')
        check(not wrong, f'{w}: top 5s (G, A, PTS, SOG, Saves) match the box scores on every day, incl. SO days {wrong[:2]}')
        check(not scroll, f'{w}: no day scrolls the page {scroll[:3]}')
        go(f'?date={DATES[0]}')
        check(page.is_disabled('#prevDay') and page.is_enabled('#nextDay'), f'{w}: arrow state on the first day')
        for q in ('?date=2026-13-45', '?view=bogus'):
            go(q)
            check(query() == f'view=day&date={latest}', f'{w}: "{q}" falls back to the defaults')
        if note_day:
            go(f'?date={note_day}')
            check(note_game['note'] in page.locator(f'.tile[data-game="{note_game["id"]}"] .t-note').inner_text(), f'{w}: note on the tile ({note_game["note"]})')

        # game panel: the latest shootout game
        go(f'?date={so_day}')
        tile = page.locator(f'.tile[data-game="{so_game["id"]}"]')
        tile.click()
        page.wait_for_function(GD_OPEN)
        check(query() == f'view=day&date={so_day}&game={so_game["id"]}', f'{w}: URL {query()}')
        heads = page.locator('.line th').all_inner_texts()[1:]
        check(heads == ['1', '2', '3', 'OT', 'SO', 'T'], f'{w}: SO linescore headings {heads}')
        line = page.locator('.line tr').evaluate_all('e => e.slice(1).map(r => [r.querySelector(".rec").textContent, ...[...r.querySelectorAll("td")].slice(1).map(d => d.textContent)])')
        check(line == [[so_game[t]['record'], *map(str, so_game[t]['linescore']), str(so_game[t]['score'])] for t in ('away', 'home')], f'{w}: linescore and records {line}')
        so_line = page.inner_text('#shootoutHead')
        cnt = lambda t: sum(1 for s in so_game['shootout'] if s['team'] == t)
        want_so = f'Shootout: {so_game["away"]["team"]} {cnt(so_game["away"]["team"])}, {so_game["home"]["team"]} {cnt(so_game["home"]["team"])}'
        check(so_line.upper() == want_so.upper(), f'{w}: "{so_line}"')  # the heading is uppercased by CSS
        goals = page.locator('#scoringSec tr.goal').evaluate_all('e => e.map(r => [r.querySelector(".clk").textContent, r.querySelector(".sc").textContent])')
        check(goals == [[s['clock'], f'{s["away"]}-{s["home"]}'] for s in so_game['scoring']], f'{w}: {len(goals)} scoring rows (no shootout goal among them)')
        links = page.locator('#scoringSec tr.goal a.plink').evaluate_all('e => e.map(a => a.getAttribute("href"))')
        exp_links = [href_of(p['player_id']) for s in so_game['scoring'] for p in ([s['scorer']] if s['scorer'] else []) + s['assists'] if href_of(p['player_id'])]
        check(links == exp_links, f'{w}: scorer and assist links ({len(links)})')
        got = page.locator('.statrow').evaluate_all('e => e.map(s => s.dataset.stat)')
        check(got == ['shotsTotal', 'powerPlayGoals', 'faceoffPercent', 'hits', 'blockedShots', 'takeaways', 'giveaways', 'penaltyMinutes'], f'{w}: 8 team stat rows')
        shots = page.locator('.statrow[data-stat="shotsTotal"] .vals span').all_inner_texts()
        check(shots == [so_game['team_stats'][s]['shotsTotal'] for s in ('away', 'home')], f'{w}: shots {shots}')
        order = page.locator('#gameDetail .sec').evaluate_all('e => e.map(s => s.querySelector(".line") ? "score" : s.querySelector("h3").textContent)')
        check(order == ['score', 'Team stats', 'Scoring summary', 'Player box score', 'Highlights'], f'{w}: sections {order}')
        shown = page.evaluate(BOXES)
        labels = DAYS[so_day]['box_labels']
        bad_rows, count, chips = [], 0, 0
        for side, rows in shown:
            b_ = so_game['box'][side]
            exp = [('Forwards', r, 'skaters') for r in b_['forwards']] + [('Defense', r, 'skaters') for r in b_['defense']] + [('Goalies', r, 'goalies') for r in b_['goalies']]
            if len(exp) != len(rows):
                bad_rows.append((side, len(rows), len(exp)))
            for (group, r, kind), got_row in zip(exp, rows):
                cols = SKATER_COLS if kind == 'skaters' else GOALIE_COLS
                want_row = [group, r['name'], chip_of(r['player_id']), href_of(r['player_id']),
                            [r['stats'][labels[kind].index(c)] for c in cols if c in labels[kind]]]
                chips += bool(want_row[2])
                count += 1
                if got_row != want_row:
                    bad_rows.append((side, got_row, want_row))
        check([x[0] for x in shown] == ['away', 'home'] and count and not bad_rows, f'{w}: {count} box rows (away first) match the day file, Forwards / Defense / Goalies, {chips} rating chips {bad_rows[:2]}')
        check(page.evaluate("() => [...document.querySelectorAll('.box .ovr:not(.none)')].every(e => { const d = document.createElement('i'); d.style.color = ratingColor(+e.textContent); return d.style.color === e.style.color })"),
              f'{w}: chips use ratingColor()')
        check(page.locator('.hl').count() == len(so_game['highlights']), f'{w}: {len(so_game["highlights"])} highlights')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: panel open, no page scroll / overflow')
        shot('game_so')
        page.evaluate("() => { const p = document.querySelector('.gd-body'); p.scrollTop += document.getElementById('boxSec').getBoundingClientRect().top - p.getBoundingClientRect().top }")
        shot('game_box')
        page.reload()
        page.wait_for_function(GD_OPEN)
        check(page.locator('.tile.sel').get_attribute('data-game') == so_game['id'], f'{w}: ?game= reload reopens it')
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
        go(f'?date={so_day}&game=nope')
        check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: unknown ?game= ignored')

        # season tabs
        go('?view=season', '#seasonBody .tables')
        for c in ('East', 'West'):
            if c == 'West':
                page.click('[data-conf-btn="West"]')
            for dv in sorted({r['division'] for r in season['standings'] if r['conference'] == c}):
                got = page.locator(f'#seasonBody [data-div="{dv}"] tr').evaluate_all('e => e.slice(1).map(r => [...r.querySelectorAll("td")].map(d => d.textContent.trim()))')
                exp = [[str(i + 1), r['name'] + (r['clincher'] or ''), *map(str, (r['gp'], r['wins'], r['losses'], r['otl'], r['points'])), f'{r["points_pct"]:.3f}'.lstrip('0'),
                        *map(str, (r['rw'], r['row'], r['gf'], r['ga'])), ('+' if r['diff'] > 0 else '') + str(r['diff']), r['l10'], r['streak'], r['home'], r['road']]
                       for i, r in enumerate(sorted((r for r in season['standings'] if r['division'] == dv), key=rank_key))]
                check(got == exp, f'{w}: {dv} standings match the season file {[x for x in zip(got, exp) if x[0] != x[1]][:1]}')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: standings, no page scroll / overflow')
        shot('standings')
        page.click('[data-tab="playoffs"]')
        for c in ('West', 'East'):
            page.click(f'[data-conf-btn="{c}"]')
            p = season['picture'][c]
            for dv, teams in p['divisions'].items():
                check(page.locator(f'#seasonBody [data-div="{dv}"] .seed-row img').evaluate_all('e => e.map(i => i.alt)') == teams, f'{w}: {dv} top 3 {teams}')
            wild = page.locator(f'#seasonBody [data-wild="{c}"] .seed-row img').evaluate_all('e => e.map(i => i.alt)')
            check(wild == p['wild_card'] + p['hunt'], f'{w}: {c} wild cards + hunt {wild}')
        check('Projected' in page.inner_text('#seasonBody') and page.evaluate(NOSCROLL), f'{w}: picture says projected, no scroll')
        shot('picture')
        page.click('[data-tab="leaders"]')
        got = page.evaluate("() => Object.fromEntries([...document.querySelectorAll('.lead-grid .card')].map(c => [c.dataset.cat, [...c.querySelectorAll('.row')].map(r => "
                            "[r.querySelector('.rk').textContent, r.querySelector('.nm').textContent, r.querySelector('.val').textContent, (r.querySelector('a') || { getAttribute: () => null }).getAttribute('href')])]))")
        exp = {k: [[str(r['rank']), r['name'], r['display'], href_of(r['player_id'])] for r in v['rows']] for k, v in season['leaders'].items()}
        check(got == exp and len(got) == 9, f'{w}: {len(got)} leader categories match the season file')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: leaders, no scroll / overflow')
        shot('leaders')
        hrefs = page.locator('.links a').evaluate_all('e => e.map(a => [a.textContent, a.href, a.target, a.rel])')
        check([x[0] for x in hrefs] == ['ESPN NHL', 'NHL.com', 'Hockey-Reference', 'r/hockey', 'NHL YouTube']
              and all(x[1].startswith('https://') and x[2] == '_blank' and 'noopener' in x[3] for x in hrefs), f'{w}: 5 outside links')
        check('fantasy' not in page.content().lower(), f'{w}: no fantasy content')

        # links into IceView: an on-ice player and a player not in the lineup
        go(f'?date={so_day}&game={so_game["id"]}')
        page.wait_for_function(GD_OPEN)
        cands = [r for s in ('home', 'away') for k in ('forwards', 'defense', 'goalies') for r in so_game['box'][s][k] if mp(r['player_id'])]
        results = {}
        ice = BASE + '/nhl/ice-view.html'
        for r in cands:
            m = mp(r['player_id'])
            if len(results) == 2:
                break
            page.goto(f'{ice}?team={m["team_abbr"]}&player={m["player_id"]}')
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            st = page.evaluate("() => ({ open: document.body.classList.contains('sb-open'), name: (document.querySelector('#sbScroll .sb-name') || {}).textContent || '', "
                               "note: (document.querySelector('#sbScroll .sb-bench-note') || {}).textContent || '', selected: document.querySelectorAll('.player-card.selected').length })")
            kind = 'bench' if st['note'] else 'ice'
            if kind not in results and st['open'] and m['name'] in st['name']:
                results[kind] = (m['name'], st)
        for kind in ('ice', 'bench'):
            check(kind in results, f'{w}: ReView link -> IceView opens the {"normal" if kind == "ice" else "not-in-the-lineup"} sidebar {results.get(kind, ("", ""))[0]}')
        go(f'?date={so_day}&game={so_game["id"]}')
        page.wait_for_function(GD_OPEN)
        link = page.locator('.box a.plink').first
        name = link.inner_text()
        with page.expect_navigation():
            link.click()
        page.wait_for_selector('body.sb-open .sb-name')
        check(name in page.inner_text('.sb-name'), f'{w}: clicking a box-score name opens IceView on {name}')
        check(page.locator('a.view-btn[href="review.html"]').count() == 1, f'{w}: IceView header ReView link')
        with page.expect_navigation():
            page.click('a.view-btn[href="review.html"]')
        page.wait_for_selector('.tile')
        check(page.url.split('?')[0].endswith('/nhl/review.html'), f'{w}: ... goes to ReView')
        page.goto(BASE + '/index.html?sport=nhl')
        page.wait_for_load_state('networkidle')
        check(page.get_attribute('#tableCard', 'href') == 'nhl/review.html' and page.get_attribute('#tableCard', 'aria-disabled') is None, f'{w}: home page NHL ReView card')

        # ------------------------------------------------ IceView "not on the ice" card
        state = """() => ({ open: document.body.classList.contains('sb-open'), url: location.search,
            name: (document.querySelector('#sbScroll .sb-name') || {}).textContent || '',
            note: (document.querySelector('#sbScroll .sb-bench-note') || {}).textContent || '',
            subs: document.querySelectorAll('#sbScroll .sb-sub, #sbScroll .sort-toggle, #sbScroll .sb-cmp-actions').length,
            text: document.getElementById('sbScroll').textContent, selected: document.querySelectorAll('.player-card.selected').length })"""

        def visit(q):
            page.goto(ice + q)
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            return page.evaluate(state)

        def closed():
            st = page.evaluate(state)
            return not st['open'] and 'player=' not in st['url']

        for team in ('VAN', 'TOR', 'CAR'):
            visit(f'?team={team}')
            on = page.evaluate('ZONE_ORDER.map(z => getStarter(z)).filter(Boolean).map(p => String(p.id))')
            bench = [str(p['player_id']) for p in master.values() if p['team_abbr'] == team and str(p['player_id']) not in on]
            pid = bench[0]
            q = f'?team={team}&player={pid}'
            s = visit(q)
            check(s['open'] and master[pid]['name'] in s['name'] and s['note'] == 'Not on the ice in the current lineup', f'{w} {team}: {master[pid]["name"]} "{s["note"]}"')
            check(s['subs'] == 0 and 'Substitutes' not in s['text'], f'{w} {team}: no substitutes')
            check(f'player={pid}' in s['url'] and s['selected'] == 0 and page.evaluate(NOSCROLL), f'{w} {team}: ?player= kept, no card selected, no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'ice_bench_{team}_{w}.png'))
            page.click('#sbScroll .sb-close')
            check(closed(), f'{w} {team}: x closes and clears ?player=')
            visit(q)
            page.keyboard.press('Escape')
            check(closed(), f'{w} {team}: Esc closes and clears ?player=')
            visit(q)
            page.locator('.court-canvas').click(position={'x': 8, 'y': 8})
            check(closed(), f'{w} {team}: empty-rink click closes and clears ?player=')
            visit(q)
            page.locator('#playersLayer .player-card[data-pos="C"] .player-dot').click()
            s = page.evaluate(state)
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1 and f'player={pid}' not in s['url'], f'{w} {team}: clicking an on-ice player shows the normal sidebar')
            s = visit(f'?team={team}&player={on[0]}')
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1, f'{w} {team}: on-ice ?player= unchanged')
            visit(q)
            page.evaluate("selectTeam(currentTeam === 'BOS' ? 'NYR' : 'BOS')")
            page.wait_for_timeout(400)
            check(closed(), f'{w} {team}: team switch closes and clears ?player=')
            check(not visit(f'?team=BOS&player={pid}')['open'] or team == 'BOS', f"{w} {team}: another team's player ignored")
        check(not visit('?team=VAN&player=nope')['open'], f'{w}: unknown id ignored')
        page.evaluate("localStorage.setItem('fieldview_nhl_sidebar', 'off')")
        check(not visit(q)['open'], f'{w}: sidebar Off: ignored')
        page.evaluate("localStorage.removeItem('fieldview_nhl_sidebar')")
        check(not errs, f'{w}: no page errors {errs}')
        page.context.close()

    serve = lambda body: (lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(body)))

    # poisoned data everywhere
    poison = '<img src=x onerror=window.__pwn=1>'
    clean = 'window.__pwn === undefined && !document.querySelector("img[src=x]")'
    side = lambda team: {'team': team, 'name': poison, 'score': poison, 'winner': True, 'record': poison, 'linescore': [poison]}
    pid = next(iter(master))
    row = lambda p: {'id': poison, 'player_id': p, 'name': poison, 'pos': poison, 'stats': ['9' + poison] * 22}
    rows = [row(p) for p in (None, '__proto__', poison, pid)]
    who = {'id': poison, 'player_id': poison, 'name': poison}
    bad_day = {'season': idx['season'], 'date': latest, 'fetched_at': poison,
               'box_labels': {'skaters': SKATER_COLS + [poison], 'goalies': GOALIE_COLS + [poison]},
               'games': [{'id': 'x1"' + poison, 'start': poison, 'status': poison, 'decided': 'so', 'note': poison, 'neutral': True, 'venue': poison,
                          'home': side('VAN<b>'), 'away': side(poison),
                          'team_stats': {'home': {'shotsTotal': poison, 'powerPlayGoals': poison, 'faceoffPercent': poison}, 'away': {}},
                          'box': {'home': {'forwards': rows, 'defense': rows, 'goalies': rows}, 'away': {'forwards': rows, 'defense': [], 'goalies': []}},
                          'scoring': [{'period': poison, 'clock': poison, 'team': poison, 'strength': poison, 'scorer': who, 'assists': [who], 'text': poison, 'away': poison, 'home': poison}],
                          'shootout': [{'team': poison, 'scorer': who, 'text': poison}],
                          'highlights': [{'title': poison, 'thumbnail': 'javascript:alert(1)', 'url': 'javascript:alert(1)'},
                                         {'title': poison, 'thumbnail': 'https://x.invalid/"' + poison, 'url': 'https://x.invalid/"' + poison}]}],
               'pending': [{'id': poison, 'start': poison, 'state': poison, 'note': poison, 'neutral': False, 'home': {'team': poison}, 'away': {'team': poison}}]}
    bad_season = json.loads(json.dumps(season))
    bad_season.update(label=poison, standings_updated=poison, leaders_updated=poison)
    for r in bad_season['standings']:
        r.update({k: poison for k in ('name', 'l10', 'streak', 'home', 'road', 'clincher')})
    bad_season['picture']['East']['wild_card'][0] = poison
    for v in bad_season['leaders'].values():
        v['label'] = poison
        v['rows'][0].update(name=poison, pos=poison, rank=poison, team=poison, display=poison, player_id=poison)
    bad_master = {**master, pid: {**master[pid], 'team_abbr': poison, 'overall_rating': 80}}
    page, errs = new_page()
    page.route('**/data/review/day_*.json', serve(bad_day))
    page.route('**/data/review/season_*.json', serve(bad_season))
    page.route('**/data/review/index.json', serve({**idx, 'label': poison, 'days': {**idx['days'], poison: {}}}))
    page.route('**/data/nhl_players_master.json', serve(bad_master))
    page.goto(BASE + '/nhl/review.html')
    page.wait_for_selector('.tile')
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.inner_text('#dayPanel') and page.inner_text('#caption').endswith('as of unknown'), 'poisoned day renders as text')
    page.locator('button.tile').first.click()
    page.wait_for_function(GD_OPEN)
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.locator('.box .nm').first.inner_text() and poison in page.inner_text('#scoringSec')
          and poison in page.inner_text('.gd-when'), 'poisoned box score, scoring and panel render as text')
    check(page.locator('.hl').count() == 1, 'non-https highlight URL dropped')
    page.keyboard.press('Escape')
    page.click(SEASON_BTN)
    for tab in ('standings', 'playoffs', 'leaders'):
        page.click(f'[data-tab="{tab}"]')
        page.wait_for_timeout(300)
        check(page.evaluate(clean) and poison in page.inner_text('#seasonBody'), f'poisoned {tab} tab renders as text')
    check(not errs, f'poisoned data: no page errors {errs}')
    page.context.close()

    # missing season file: the day view still works
    page, errs = new_page()
    page.route('**/data/review/season_*.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/nhl/review.html')
    page.wait_for_selector('.tile')
    for tab in ('standings', 'playoffs', 'leaders'):
        page.click(SEASON_BTN)
        page.click(f'[data-tab="{tab}"]')
        check('No data' in page.inner_text('#seasonBody'), f'missing season file: {tab} message')
    page.click(DAY_BTN)
    check(page.locator('button.tile').count() == len(DAYS[latest]['games']) and not errs, f'missing season file: day view renders {errs}')
    check(page.locator('header.header').get_by_text('Credits').count() >= 1, 'Credits & disclaimer link in header')
    page.context.close()
    page, errs = new_page()
    page.route(f'**/data/review/day_{latest}.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/nhl/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("Could not load")')
    page.click('#prevDay')
    page.wait_for_selector('.tile')
    check(not errs, 'missing day file: message, arrows still work')
    page.context.close()
    page, errs = new_page()
    page.route('**/data/review/index.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/nhl/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("No ReView data")')
    check(not errs and not page.locator('#dayNav').is_visible(), 'missing index: message, no date controls')
    b.close()
print('\nFAILS:', fails if fails else 'none')
sys.exit(1 if fails else 0)
