"""Playwright check for nba/review.html and CourtView's "not on the court" card. Real data, 1280x900 and 1920x1080.
Run from the repo root with `python -m http.server 8765` up (or pass a base URL, e.g. https://fieldviewsports.com:
the expected values come from the local data files, so they must match what is deployed).

ReView: default view / day / caption, ?view= ?date= ?game= round trips, arrows (every stored day, empty days skipped)
and date picker, the day's top 5s recomputed independently for every day, scoreboard tiles, game panel (open and every
close path; linescore, team stats, box score and highlights against the day file; full width under 800px), links to the
player's current team, the three Season tabs against the season file, no page scroll / sideways overflow, a SIMULATED
partial day with postponed and Cup final games, poisoned strings, missing season / day files.
Data: every stored box score adds up to the team's points; standings equal a tally of the stored finals.
CourtView: ?player= for a bench player (3 players), close paths, switching to a court player, ignored cases.
Google Analytics requests are blocked. Screenshots go to nba/tests/screens/ (gitignored).
Usage: fieldview_env\\Scripts\\python.exe nba/tests/check_review_nba.py [base_url]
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


idx = load('nba/data/review/index.json')
season = load(f'nba/data/review/season_{idx["season"]}.json')
master = load('nba/data/nba_players_master.json')
DATES = sorted(idx['days'])
DAYS = {d: load(f'nba/data/review/day_{d}.json') for d in DATES}
latest = idx['latest_day']
# The simulated partial day below is built from a real day with 6+ finals. latest_day (and a mid-evening snapshot's
# newest days) can have fewer, or be partial: use the most recent COMPLETE day that has 6+ finals, and fail only
# if the stored season has none.
RICH_MIN = 6
rich_days = [d for d in DATES if not DAYS[d].get('partial') and len(DAYS[d]['games']) >= RICH_MIN]
rich = rich_days[-1] if rich_days else None
check(rich is not None, f'data: a complete day with {RICH_MIN}+ finals exists (using {rich}; latest_day {latest} has {len(DAYS[latest]["games"])})')
if rich is None:
    print('\nFAILS:', fails)
    sys.exit(1)

NOSCROLL = ('document.documentElement.scrollHeight <= innerHeight && document.body.scrollHeight <= innerHeight'
            ' && document.documentElement.scrollWidth <= innerWidth && document.body.scrollWidth <= innerWidth')
NOHSCROLL = ('[...document.querySelectorAll("#dayPanel, #seasonBody, #gameDetail, .gd-body, .score-wrap, .card")]'
             '.every(e => e.scrollWidth <= e.clientWidth + 1)')
GD_OPEN = 'document.body.classList.contains("game-open")'
DAY_BTN, SEASON_BTN = '#viewSeg [data-view="day"]', '#viewSeg [data-view="season"]'
VISIBLE = ('() => Object.fromEntries(["dayPanel", "seasonPanel", "dayNav", "caption"].map(id => '
           '[id, document.getElementById(id).getClientRects().length > 0]))')
DAY_ONLY = {'dayPanel': True, 'seasonPanel': False, 'dayNav': True, 'caption': True}
CATS = [('pts', 'PTS'), ('reb', 'REB'), ('ast', 'AST'), ('tpm', '3PT'), ('stl', 'STL'), ('blk', 'BLK')]
COMBO = """() => Object.fromEntries([...document.querySelectorAll('.combo .card')].map(c => [c.dataset.cat,
    [...c.querySelectorAll('.row')].map(r => [r.querySelector('.nm').textContent, +r.querySelector('.val').textContent])]))"""
# every box table as shown: [side, labels, [[group, name, chip, href, [cells]]]]
BOXES = """() => [...document.querySelectorAll('.box .card')].map(c => { let group = null; const rows = [];
    for (const tr of [...c.querySelectorAll('tr')].slice(1)) {
      if (tr.classList.contains('grp')) { group = tr.textContent; continue; }
      rows.push([group, tr.querySelector('.nm').textContent, tr.querySelector('.ovr').textContent,
        (tr.querySelector('a.plink') || { getAttribute: () => null }).getAttribute('href'),
        [...tr.querySelectorAll('td')].slice(1).map(e => e.textContent)]); }
    return [c.dataset.side, [...c.querySelectorAll('th')].slice(1).map(e => e.textContent), rows]; })"""
STAT_ROWS = [('fieldGoalPct', 'fieldGoalsMade-fieldGoalsAttempted'), ('threePointFieldGoalPct', 'threePointFieldGoalsMade-threePointFieldGoalsAttempted'),
             ('freeThrowPct', 'freeThrowsMade-freeThrowsAttempted'), ('totalRebounds', None), ('offensiveRebounds', None), ('assists', None),
             ('totalTurnovers', None), ('pointsInPaint', None), ('fastBreakPoints', None), ('largestLead', None)]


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


def expected_leaders(data):
    """Independent of the page: top 5 per category over every player row of the day; ties alphabetical."""
    out = {}
    for key, col in CATS:
        i = data['box_labels'].index(col) if data['games'] else 0
        rows = []
        for g in data['games']:
            for side in ('home', 'away'):
                for r in g['box'][side]:
                    if 'stats' in r:
                        v = int(r['stats'][i].split('-')[0])
                        if v > 0:
                            rows.append((r['name'], v))
        rows.sort(key=lambda t: (-t[1], t[0].casefold()))  # an apostrophe or hyphen sorts before letters, as localeCompare does
        out[key] = [list(t) for t in rows[:5]]
    return out


def href_of(pid):
    m = master.get(pid or '')
    return f'court-view.html?team={m["team"]}&player={pid}' if m else None


# ------------------------------------------------------------ data
games = [(d, g) for d in DATES for g in DAYS[d]['games']]
bad = []
for d, g in games:
    i = DAYS[d]['box_labels'].index('PTS')
    for side in ('home', 'away'):
        total = sum(int(r['stats'][i]) for r in g['box'][side] if 'stats' in r)
        if total != g[side]['score'] or sum(g[side]['linescore']) != g[side]['score']:
            bad.append((d, g['id'], side, total, g[side]['score']))
check(not bad, f'data: {len(games)} stored games, box score points and linescores equal the team score {bad[:5]}')
check(all(idx['days'][d] == {'final': len(DAYS[d]['games']), 'pending': len(DAYS[d].get('pending', [])),
                             'postponed': len(DAYS[d].get('postponed', []))} for d in DATES), f'data: index matches {len(DATES)} day files')
check(sorted(os.path.basename(f)[4:-5] for f in glob.glob('nba/data/review/day_*.json')) == DATES, 'data: no unindexed day file')
# Standings are fetched separately from the day files, so a mid-evening snapshot can have them behind or ahead of a
# PARTIAL day's stored finals. lo = tally of complete days, hi = tally of every stored final: with no partial day
# they must be equal to the standings; with one, each team's record must lie between them.
lo, hi = {}, {}
for d, g in games:
    if g['stage'] in ('regular', 'cup_group', 'cup_knockout'):
        for side in ('home', 'away'):
            i = 0 if g[side]['winner'] else 1
            hi.setdefault(g[side]['team'], [0, 0])[i] += 1
            if not DAYS[d].get('partial'):
                lo.setdefault(g[side]['team'], [0, 0])[i] += 1
off = [(r['team'], r['wins'], r['losses'], lo.get(r['team']), hi.get(r['team'])) for r in season['standings']
       if not all(lo.get(r['team'], [0, 0])[i] <= v <= hi.get(r['team'], [0, 0])[i] for i, v in enumerate((r['wins'], r['losses'])))]
check(len(season['standings']) == 30 and not off, f'data: standings equal a tally of the stored finals (partial days: between the two tallies) {off}')
for c in ('East', 'West'):
    rows = sorted((r for r in season['standings'] if r['conference'] == c), key=lambda r: r['seed'])
    best = max(r['wins'] - r['losses'] for r in rows)
    gb = [f'{(best - r["wins"] + r["losses"]) / 2:g}' if best != r['wins'] - r['losses'] else '-' for r in rows]
    check([r['seed'] for r in rows] == list(range(1, 16)) and [r['gb'] for r in rows] == gb, f'data: {c} seeds 1-15 and conference games-behind')
    check(season['picture'][c] == {'playoffs': [r['team'] for r in rows[:6]], 'playin': [r['team'] for r in rows[6:10]]}, f'data: {c} picture = seeds 1-6 / 7-10')

# the newest day with two or more finals, and the days around the first gap in the calendar
gap = next(((a, b) for a, b in zip(DATES, DATES[1:]) if (date.fromisoformat(b) - date.fromisoformat(a)).days > 1), None)
ot_day, ot = next(((d, g) for d, g in reversed(games) if '2OT' in g['status']), next((d, g) for d, g in reversed(games) if 'OT' in g['status']))
cup_day, cup = next((d, g) for d, g in reversed(games) if g['stage'] == 'cup_group')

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
        shot = lambda name: page.screenshot(path=os.path.join(SHOTS, f'{name}_{w}.png'))

        def go(query='', wait='.tile'):
            page.goto(BASE + '/nba/review.html' + query)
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
        check(page.is_disabled('#nextDay') == (latest == DATES[-1]) and page.is_enabled('#prevDay'), f'{w}: arrow state on the latest day')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: day view, no page scroll / sideways overflow')
        shot('day')

        # arrows visit every stored day (and only those), both ways; top 5s and tiles for each
        seen, wrong, scroll = [page.input_value('#datePick')], [], []
        go(f'?date={DATES[-1]}')
        seen = [DATES[-1]]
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
        if gap:
            check(seen.index(gap[0]) == seen.index(gap[1]) + 1, f'{w}: arrows jump from {gap[1]} to {gap[0]}')
        go(f'?date={DATES[-1]}')
        check(page.evaluate(COMBO) == expected_leaders(DAYS[DATES[-1]]) and not wrong, f'{w}: top 5s match the box scores on every day {wrong[:2]}')
        check(not scroll, f'{w}: no day scrolls the page {scroll}')
        go(f'?date={DATES[0]}')
        check(page.is_disabled('#prevDay'), f'{w}: previous disabled on the first day')
        fwd = [DATES[0]]
        while page.is_enabled('#nextDay'):
            page.click('#nextDay')
            fwd.append(page.input_value('#datePick'))
            on_day(fwd[-1])
        check(fwd == DATES and query() == f'view=day&date={DATES[-1]}', f'{w}: next arrow walks forward to the last day')

        # date picker, empty days, bad parameters
        page.fill('#datePick', cup_day)
        on_day(cup_day)
        check(query() == f'view=day&date={cup_day}', f'{w}: date picker -> {cup_day}')
        check(page.locator(f'.tile[data-game="{cup["id"]}"] .t-note').inner_text() == 'Cup · Group play', f'{w}: Cup note on the tile')
        shot('cup_day')
        if gap:
            empty = date.fromordinal(date.fromisoformat(gap[0]).toordinal() + 1).isoformat()
            go(f'?date={empty}', '#dayPanel .msg:has-text("No games")')
            check(query() == f'view=day&date={empty}' and page.inner_text('#caption') == long_date(empty), f'{w}: empty day {empty}: message')
            page.click('#prevDay')
            on_day(gap[0])
            go(f'?date={empty}', '#dayPanel .msg:has-text("No games")')
            page.click('#nextDay')
            on_day(gap[1])
            check(True, f'{w}: arrows leave the empty day to {gap[0]} / {gap[1]}')
        for q in ('?date=2026-13-45', '?date=nonsense', '?view=bogus'):
            go(q)
            check(query() == f'view=day&date={latest}' and page.evaluate(VISIBLE) == DAY_ONLY, f'{w}: "{q}" falls back to the defaults')

        # view toggle round trip
        go(f'?date={cup_day}')
        page.click(SEASON_BTN)
        check(page.evaluate(VISIBLE) == {'dayPanel': False, 'seasonPanel': True, 'dayNav': False, 'caption': False}, f'{w}: Season view only')
        check(query() == f'view=season&date={cup_day}', f'{w}: URL {query()}')
        go('?' + query(), '#seasonBody .tables')
        check(page.evaluate(VISIBLE)['seasonPanel'] and page.get_attribute(SEASON_BTN, 'aria-pressed') == 'true', f'{w}: reload keeps Season')
        page.click(DAY_BTN)
        check(page.evaluate(VISIBLE) == DAY_ONLY and query() == f'view=day&date={cup_day}', f'{w}: back to the same day')

        # season tabs
        go('?view=season', '#seasonBody .tables')
        for c in ('East', 'West'):
            got = page.locator(f'#seasonBody [data-conf="{c}"] tr').evaluate_all('e => e.slice(1).map(r => [...r.querySelectorAll("td")].map(d => d.textContent.trim()))')
            exp = [[str(r['seed']), r['name'], f'{r["wins"]}-{r["losses"]}', f'{r["pct"]:.3f}'.lstrip('0'), r['gb'], r['l10'], r['streak'], r['home'], r['road'],
                    ('+' if r['diff'] > 0 else '') + f'{r["diff"]:.1f}'] for r in sorted(season['standings'], key=lambda r: r['seed']) if r['conference'] == c]
            check(got == exp, f'{w}: {c} standings table matches the season file {[x for x in zip(got, exp) if x[0] != x[1]][:2]}')
        check(season['standings_updated'] in page.inner_text('#seasonHead'), f'{w}: standings updated caption')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: standings, no page scroll / overflow')
        shot('standings')
        page.click('[data-tab="playoffs"]')
        for c in ('East', 'West'):
            card = page.locator(f'#seasonBody [data-conf="{c}"]')
            logos = card.locator('.seed-row img').evaluate_all('e => e.map(i => i.alt)')
            ranks = card.locator('.seed-row .rk').all_inner_texts()
            check(logos == season['picture'][c]['playoffs'] + season['picture'][c]['playin'] and ranks == [str(i) for i in range(1, 11)], f'{w}: {c} picture {logos}')
        check(page.locator('.hunt-head').count() == 2 and page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: play-in headings, no scroll')
        shot('picture')
        page.click('[data-tab="leaders"]')
        got = page.evaluate("() => Object.fromEntries([...document.querySelectorAll('.lead-grid .card')].map(c => [c.dataset.cat, [...c.querySelectorAll('.row')].map(r => "
                            "[r.querySelector('.rk').textContent, r.querySelector('.nm').textContent, r.querySelector('.val').textContent, (r.querySelector('a') || { getAttribute: () => null }).getAttribute('href')])]))")
        exp = {k: [[str(r['rank']), r['name'], f'{r["value"]:.1f}' + ('%' if k.endswith('_pct') else ''), href_of(r['id'])] for r in v] for k, v in season['leaders'].items()}
        # toFixed and Python can round an exact half differently: compare values numerically
        same = set(got) == set(exp) and len(got) == 9 and all(
            len(got[k]) == len(exp[k]) and all(a[:2] == e[:2] and a[3] == e[3] and abs(float(a[2].rstrip('%')) - float(e[2].rstrip('%'))) < 0.11
                                                for a, e in zip(got[k], exp[k])) for k in exp)
        check(same, f'{w}: 9 leader categories match the season file ({sum(len(v) for v in got.values())} rows)')
        check(season['leaders_updated'] in page.inner_text('#seasonHead') and page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: leaders, no scroll / overflow')
        shot('leaders')

        # outside links, no fantasy content
        hrefs = page.locator('.links a').evaluate_all('e => e.map(a => [a.textContent, a.href, a.target, a.rel])')
        check([x[0] for x in hrefs] == ['ESPN NBA', 'NBA.com', 'Basketball-Reference', 'r/nba', 'NBA YouTube']
              and all(x[1].startswith('https://') and x[2] == '_blank' and 'noopener' in x[3] for x in hrefs), f'{w}: 5 outside links')
        check('fantasy' not in page.content().lower(), f'{w}: no fantasy content')

        # game panel (the overtime game)
        go(f'?date={ot_day}')
        tile = page.locator(f'.tile[data-game="{ot["id"]}"]')
        tile.click()
        page.wait_for_function(GD_OPEN)
        dbox = page.locator('#gameDetail').bounding_box()
        check(abs(dbox['width'] - 0.85 * w) < 2 and round(dbox['x'] + dbox['width']) == w and round(dbox['y']) == 52 and round(dbox['y'] + dbox['height']) == h,
              f'{w}: panel {dbox["width"]:.0f}px, full height under the header')
        check(query() == f'view=day&date={ot_day}&game={ot["id"]}', f'{w}: URL {query()}')
        heads = page.locator('.line th').all_inner_texts()[1:]
        periods = len(ot['home']['linescore'])
        check(heads == ['1', '2', '3', '4', 'OT', '2OT', '3OT', '4OT'][:periods] + ['T'] and periods > 4, f'{w}: {ot["status"]} linescore headings {heads}')
        line = page.locator('.line tr').evaluate_all('e => e.slice(1).map(r => [r.querySelector(".rec").textContent, ...[...r.querySelectorAll("td")].slice(1).map(d => d.textContent)])')
        check(line == [[ot[t]['record'], *map(str, ot[t]['linescore']), str(ot[t]['score'])] for t in ('away', 'home')], f'{w}: linescore and records {line}')
        got = page.locator('.statrow').evaluate_all('e => e.map(s => [s.dataset.stat, ...[...s.querySelectorAll(".vals span")].map(x => x.textContent)])')
        exp = [[k] + [f'{ot["team_stats"][s][made]} ({ot["team_stats"][s][k]}%)' if made else ot['team_stats'][s][k] for s in ('away', 'home')] for k, made in STAT_ROWS]
        check(got == exp, f'{w}: 10 team stat rows match')
        order = page.locator('#gameDetail .sec').evaluate_all('e => e.map(s => s.querySelector(".line") ? "score" : s.querySelector("h3").textContent)')
        check(order == ['score', 'Team stats', 'Player box score', 'Highlights'], f'{w}: sections {order}')
        shown = page.evaluate(BOXES)
        labels = DAYS[ot_day]['box_labels']
        check([x[0] for x in shown] == ['away', 'home'] and all(x[1] == labels for x in shown), f'{w}: away then home, {len(labels)} columns')
        bad, count, chips = [], 0, 0
        for side, _, rows in shown:
            src = ot['box'][side]
            played = [r for r in src if 'stats' in r]
            exp = ([('Starters', r) for r in played if r['starter']] + [('Bench', r) for r in played if not r['starter']]
                   + [('Did not play', r) for r in src if 'stats' not in r])
            if len(exp) != len(rows):
                bad.append((side, len(rows), len(exp)))
            for (group, r), got in zip(exp, rows):
                m = master.get(r['id'] or '')
                ovr = str(m['overall_rating']) if m and m.get('overall_rating') else ''
                chips += bool(ovr)
                count += 1
                want = [group, r['name'], ovr, href_of(r['id']), r['stats'] if 'stats' in r else [r['dnp'] or '—']]
                if got != want:
                    bad.append((side, got, want))
        check(count and not bad, f'{w}: {count} box rows match the day file, split starters / bench / DNP ({chips} 2K chips) {bad[:3]}')
        check(page.evaluate("() => [...document.querySelectorAll('.box .ovr:not(.none)')].every(e => { const d = document.createElement('i'); d.style.color = ratingColor(+e.textContent); return d.style.color === e.style.color })"),
              f'{w}: chips use ratingColor()')
        check(page.locator('.hl').count() == len(ot['highlights']), f'{w}: {len(ot["highlights"])} highlights')
        if ot['highlights']:
            a = page.locator('.hl').first
            check(a.get_attribute('target') == '_blank' and 'noopener' in a.get_attribute('rel') and a.get_attribute('href').startswith('https://'), f'{w}: highlight opens in a new tab')
        check(page.locator('.tile.sel').count() == 1 and page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: selected tile, no scroll / overflow')
        rail = page.locator('.tile').evaluate_all('e => e.map(t => { const r = t.getBoundingClientRect(); return [r.x, r.right] })')
        check(len({round(x) for x, _ in rail}) == 1 and max(r for _, r in rail) <= dbox['x'], f'{w}: scoreboard is one column left of the panel')
        check(not page.locator('.combo').is_visible() and not page.locator('.links').is_visible(), f'{w}: leaders and links hidden behind the panel')
        shot('game')
        page.evaluate("() => { const p = document.querySelector('.gd-body'); p.scrollTop += document.getElementById('boxSec').getBoundingClientRect().top - p.getBoundingClientRect().top }")
        shot('game_box')
        check(page.evaluate(NOSCROLL), f'{w}: scrolling inside the panel does not scroll the page')

        page.reload()
        page.wait_for_function(GD_OPEN)
        check(page.locator('.tile.sel').get_attribute('data-game') == ot['id'], f'{w}: ?game= reload reopens it')
        page.click('#gameDetail h3 >> nth=0')
        check(page.evaluate(GD_OPEN), f'{w}: click inside keeps it open')
        other = next(g for g in DAYS[ot_day]['games'] if g['id'] != ot['id']) if len(DAYS[ot_day]['games']) > 1 else None
        if other:
            page.locator(f'.tile[data-game="{other["id"]}"]').click()
            check(page.evaluate(GD_OPEN) and f'game={other["id"]}' in page.url, f'{w}: another tile switches games')
        page.click('.gd-back')
        check(not page.evaluate(GD_OPEN) and 'game=' not in page.url and page.locator('.combo').is_visible(), f'{w}: Back closes and drops ?game=')
        tile.click()
        page.click('.gd-close')
        check(not page.evaluate(GD_OPEN), f'{w}: x closes')
        tile.click()
        page.keyboard.press('Escape')
        check(not page.evaluate(GD_OPEN), f'{w}: Esc closes')
        tile.click()
        page.mouse.click(5, h - 5)
        check(not page.evaluate(GD_OPEN), f'{w}: click outside (left of the panel) closes')
        tile.click()
        page.click('.logo + .header-divider', force=True)
        check(not page.evaluate(GD_OPEN), f'{w}: click outside (header) closes')
        tile.click()
        page.click('#fvCreditsBtn')
        page.keyboard.press('Escape')
        check(page.evaluate(GD_OPEN) and page.locator('#fvCredits').count() == 0, f'{w}: Esc on the credits popup leaves the panel')
        tile.click()
        check(not page.evaluate(GD_OPEN), f'{w}: same tile toggles closed')
        tile.click()
        page.click('#prevDay')
        check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: changing the day closes the panel')
        go(f'?date={ot_day}')
        tile.click()
        page.click(SEASON_BTN)
        check(not page.evaluate(GD_OPEN) and query() == f'view=season&date={ot_day}', f'{w}: switching view closes the panel')
        go(f'?view=season&date={ot_day}&game={ot["id"]}')
        page.wait_for_function(GD_OPEN)
        check(page.evaluate(VISIBLE) == DAY_ONLY and 'view=day' in page.url, f'{w}: ?game= opens in the Day view')
        go(f'?date={ot_day}&game=nope')
        check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: unknown ?game= ignored')
        busiest = max(DATES, key=lambda d: len(DAYS[d]['games']))
        last_id = max(DAYS[busiest]['games'], key=lambda g: g['tip'])['id']
        go(f'?date={busiest}&game={last_id}')
        page.wait_for_function(GD_OPEN)
        t, p = page.locator('.tile.sel').bounding_box(), page.locator('#dayPanel').bounding_box()
        check(t['y'] >= p['y'] and t['y'] + t['height'] <= p['y'] + p['height'] and page.evaluate(NOSCROLL),
              f'{w}: {len(DAYS[busiest]["games"])}-game day, last tile scrolled into view')

        # a box-score player now on another team links to his current team
        moved = next(((d, g, r) for d, g in reversed(games) for s in ('home', 'away') for r in g['box'][s]
                      if r['id'] in master and master[r['id']]['team'] != g[s]['team']), None)
        if moved:
            d, g, r = moved
            go(f'?date={d}&game={g["id"]}')
            page.wait_for_function(GD_OPEN)
            link = page.locator(f'.box a.plink[href$="player={r["id"]}"]')
            check(link.get_attribute('href') == href_of(r['id']), f'{w}: {r["name"]} links to his current team ({master[r["id"]]["team"]})')
            with page.expect_navigation():
                link.click()
            page.wait_for_selector('body.sb-open .sb-name')
            check(r['name'] in page.inner_text('.sb-name'), f'{w}: ... and CourtView opens his card')
        else:
            print(f'     {w}: no stored box-score player has changed team')

        # a top-5 link opens CourtView on that player (court or bench card)
        go()
        link = page.locator('.combo [data-cat="pts"] a.plink').first
        name = link.inner_text()
        with page.expect_navigation():
            link.click()
        page.wait_for_selector('body.sb-open .sb-name')
        check(name in page.inner_text('.sb-name'), f'{w}: leader link -> CourtView {name}')
        check(page.locator('a.view-btn[href="review.html"]').count() == 1, f'{w}: CourtView header ReView link')
        with page.expect_navigation():
            page.click('a.view-btn[href="review.html"]')
        page.wait_for_selector('.tile')
        check(page.url.split('?')[0].endswith('/nba/review.html'), f'{w}: ... goes to ReView')
        page.goto(BASE + '/index.html?sport=nba')
        page.wait_for_load_state('networkidle')
        check(page.get_attribute('#tableCard', 'href') == 'nba/review.html' and page.get_attribute('#tableCard', 'aria-disabled') is None
              and 'Box Scores' in page.text_content('#reviewFeatures'), f'{w}: home page NBA ReView card')
        page.click('#sportBtnMlb')
        check(page.get_attribute('#tableCard', 'href') == 'mlb/review.html', f'{w}: switching sport moves the ReView link to MLB')

        # ------------------------------------------------ CourtView bench card
        state = """() => ({ open: document.body.classList.contains('sb-open'), url: location.search,
            name: (document.querySelector('#sbScroll .sb-name') || {}).textContent || '',
            note: (document.querySelector('#sbScroll .sb-bench-note') || {}).textContent || '',
            subs: document.querySelectorAll('#sbScroll .sb-sub, #sbScroll .sort-toggle, #sbScroll .sb-cmp-actions').length,
            adv: document.querySelectorAll('#sbScroll .sb-stat').length, table: document.querySelectorAll('#sbScroll .sb-tbl3').length,
            text: document.getElementById('sbScroll').textContent, selected: document.querySelectorAll('.player-card.selected').length })"""
        cv = BASE + '/nba/court-view.html'

        def visit(q):
            page.goto(cv + q)
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            return page.evaluate(state)

        def closed():
            st = page.evaluate(state)
            return not st['open'] and 'player=' not in st['url']

        for team in ('LAL', 'BOS', 'DEN'):
            visit(f'?team={team}')
            bench = page.evaluate('(() => { const s = new Set(ZONE_ORDER.map(z => getStarter(z)?.id)); '
                                  'return teamPlayers.filter(p => !s.has(p.id)).sort(byMpg).map(p => String(p.id)) })()')
            starters = page.evaluate('ZONE_ORDER.map(z => String(getStarter(z).id))')
            pid = bench[0]
            who = master[pid]['name']
            q = f'?team={team}&player={pid}'
            s = visit(q)
            check(s['open'] and who in s['name'] and s['note'] == 'Not on the court in the current lineup', f'{w} {team}: {who} "{s["note"]}"')
            check(s['subs'] == 0 and 'Substitutes' not in s['text'] and 'Swap' not in s['text'], f'{w} {team}: no substitutes or Swap')
            check(s['table'] == 1 and s['adv'] == 7 and 'Advanced Stats' in s['text'] and 'Season Stats' in s['text'], f'{w} {team}: advanced ({s["adv"]} rows) and season stats')
            check(f'player={pid}' in s['url'] and s['selected'] == 0, f'{w} {team}: ?player= kept, no card selected')
            check(page.evaluate(NOSCROLL), f'{w} {team}: bench card, no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'bench_{team}_{w}.png'))
            page.click('#sbScroll .sb-close')
            check(closed(), f'{w} {team}: x closes and clears ?player=')
            visit(q)
            page.keyboard.press('Escape')
            check(closed(), f'{w} {team}: Esc closes and clears ?player=')
            visit(q)
            page.locator('.court-canvas').click(position={'x': 8, 'y': 8})
            check(closed(), f'{w} {team}: empty-court click closes and clears ?player=')
            visit(q)
            page.locator('#playersLayer .player-card[data-pos="PG"] .player-dot').click()
            s = page.evaluate(state)
            check(s['note'] == '' and s['subs'] > 0 and 'Substitutes' in s['text'] and s['selected'] == 1 and f'player={pid}' not in s['url'],
                  f'{w} {team}: clicking a court player shows the normal sidebar')
            s = visit(f'?team={team}&player={starters[0]}')
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1, f'{w} {team}: on-court ?player= unchanged')
            visit(q)
            page.evaluate("selectTeam(currentTeam === 'MIA' ? 'PHX' : 'MIA')")
            page.wait_for_timeout(400)
            check(closed() and 'team=MIA' in page.url, f'{w} {team}: team switch closes and clears ?player=')
            check(not visit(f'?team=MIA&player={pid}')['open'], f"{w} {team}: another team's player ignored")
        check(not visit('?team=LAL&player=nope')['open'], f'{w}: unknown id ignored')
        page.evaluate("localStorage.setItem('fieldview_nba_sidebar', 'off')")
        check(not visit(q)['open'] and page.locator('#benchList').is_visible(), f'{w}: sidebar Off: ignored')
        page.evaluate("localStorage.removeItem('fieldview_nba_sidebar')")
        check(not errs, f'{w}: no page errors {errs}')
        page.context.close()

    # narrow screens: full-width panel, no page scroll
    for (w, h) in [(1000, 800), (700, 900)]:
        page, errs = new_page(w, h)
        page.goto(BASE + f'/nba/review.html?date={ot_day}&game={ot["id"]}')
        page.wait_for_function(GD_OPEN)
        page.wait_for_load_state('networkidle')
        if w < 768:  # the shared small-screen notice adds its own height above the header until dismissed
            page.evaluate("() => localStorage.setItem('fieldview_smallscreen_dismissed', '1')")
            page.reload()
            page.wait_for_function(GD_OPEN)
            page.wait_for_load_state('networkidle')
        dbox = page.locator('#gameDetail').bounding_box()
        want = w if w <= 800 else min(0.85 * w, w - 160)
        check(abs(dbox['width'] - want) < 2 and abs(dbox['y'] + dbox['height'] - h) < 1, f'{w}: panel {dbox["width"]:.0f}px, to the bottom')
        check(page.evaluate(NOSCROLL), f'{w}: no page scroll / sideways page overflow')
        page.screenshot(path=os.path.join(SHOTS, f'game_{w}.png'))
        page.click('.gd-back')
        check(not page.evaluate(GD_OPEN) and not errs, f'{w}: Back closes, no errors {errs}')
        page.context.close()

    serve = lambda body: (lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(body)))

    # SIMULATED partial day: finals, a pending game, an in-progress game, a postponed game and a Cup final
    src = DAYS[rich]
    fake_date = date.fromordinal(date.fromisoformat(DATES[-1]).toordinal() + 1).isoformat()
    stub = lambda g, i, **extra: {'id': f'p{i}', 'tip': f'{fake_date}T0{i}:30Z', 'stage': 'regular', 'note': None,
                                  'home': {'team': g['home']['team']}, 'away': {'team': g['away']['team']}, **extra}
    final = [dict(src['games'][0], stage='cup_final', note='NBA Cup Championship')] + src['games'][1:3]
    part = {'season': idx['season'], 'date': fake_date, 'fetched_at': src['fetched_at'], 'box_labels': src['box_labels'], 'games': final,
            'partial': True, 'games_remaining': 2,
            'pending': [stub(src['games'][3], 1, state='pre'), stub(src['games'][4], 2, state='in', stage='playin', note='NBA Play-In - East')],
            'postponed': [stub(src['games'][5], 3, note='Postponed due to court condensation')]}
    fake_idx = {**idx, 'days': {**idx['days'], fake_date: {'final': 3, 'pending': 2, 'postponed': 1}}, 'current_day': fake_date}
    for (w, h) in [(1280, 900), (1920, 1080)]:
        page, errs = new_page(w, h)
        page.route('**/data/review/index.json', serve(fake_idx))
        page.route(f'**/data/review/day_{fake_date}.json', serve(part))
        page.goto(BASE + '/nba/review.html')
        page.wait_for_selector('.tile')
        check(page.input_value('#datePick') == latest, f'partial {w}: default stays on latest_day')
        # go to the simulated day directly: a real stored partial day can sit between latest_day and it
        page.goto(BASE + f'/nba/review.html?date={fake_date}')
        page.wait_for_selector('.tile.pending')
        cap = page.inner_text('#caption')
        check(cap == f'{long_date(fake_date)}, in progress: 2 games left, as of {as_of(src["fetched_at"])}', f'partial {w}: caption "{cap}"')
        check(page.locator('button.tile').count() == 3 and page.locator('.tile.pending').count() == 2 and page.locator('.tile.ppd').count() == 1, f'partial {w}: 3 final, 2 pending, 1 PPD')
        texts = page.locator('.tile.pending, .tile.ppd').evaluate_all('e => e.map(t => t.querySelector(".t-status").textContent.trim())')
        check(texts == ['7:30 PM CT', 'In progress at update', 'PPD'], f'partial {w}: tile statuses {texts}')
        check(page.locator('.tile.ppd').get_attribute('title') == 'Postponed due to court condensation' and page.locator('.tile.ppd .pts').all_inner_texts() == ['', ''], f'partial {w}: PPD has no score')
        notes = page.locator('.t-note').all_inner_texts()
        check('Cup final' in notes and 'Play-In - East' in notes, f'partial {w}: stage notes {notes}')
        page.locator('.tile.pending').first.click()
        page.locator('.tile.ppd').click()
        check(not page.evaluate(GD_OPEN), f'partial {w}: unplayed games have no panel')
        check(page.evaluate(COMBO) == expected_leaders(part), f'partial {w}: top 5s from the finals only')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'partial {w}: no page scroll / overflow')
        page.screenshot(path=os.path.join(SHOTS, f'partial_SIMULATED_{w}.png'))
        page.locator('button.tile').first.click()
        check('does not count in the standings' in page.inner_text('.gd-when'), f'partial {w}: Cup final note in the panel')
        check(not errs, f'partial {w}: no errors {errs}')
        page.context.close()

    # poisoned data everywhere
    poison = '<img src=x onerror=window.__pwn=1>'
    clean = 'window.__pwn === undefined && !document.querySelector("img[src=x]")'
    side = lambda team: {'team': team, 'name': poison, 'score': poison, 'winner': True, 'record': poison, 'linescore': [poison]}
    row = lambda pid, **k: {'id': pid, 'name': poison, 'pos': poison, **k}
    labels = ['MIN', 'PTS', 'FG', '3PT', 'FT', 'REB', 'AST', 'TO', 'STL', 'BLK', poison]
    pid = next(iter(master))
    rows = [row(p, starter=True, stats=['9' + poison] * len(labels)) for p in (None, '__proto__', poison, pid)] + [row(None, dnp=poison)]
    bad_day = {'season': idx['season'], 'date': latest, 'fetched_at': poison, 'box_labels': labels, 'partial': True, 'games_remaining': 1,
               'games': [{'id': 'x1"' + poison, 'tip': poison, 'status': poison, 'stage': 'playoffs', 'note': poison, 'venue': poison,
                          'home': side('LAL<b>'), 'away': side(poison),
                          'team_stats': {'home': {k: poison for k, _ in STAT_ROWS} | {m: poison for _, m in STAT_ROWS if m}, 'away': {}},
                          'box': {'home': rows, 'away': rows},
                          'highlights': [{'title': poison, 'thumbnail': 'javascript:alert(1)', 'url': 'javascript:alert(1)'},
                                         {'title': poison, 'thumbnail': 'https://x.invalid/"' + poison, 'url': 'https://x.invalid/"' + poison}]}],
               'pending': [{'id': poison, 'tip': poison, 'state': poison, 'stage': 'playin', 'note': poison, 'home': {'team': poison}, 'away': {'team': poison}}],
               'postponed': [{'id': poison, 'tip': poison, 'stage': 'regular', 'note': poison, 'home': {'team': poison}, 'away': {'team': poison}}]}
    bad_season = json.loads(json.dumps(season))
    bad_season.update(label=poison, standings_updated=poison, leaders_updated=poison)
    for r in bad_season['standings']:
        r.update({k: poison for k in ('name', 'gb', 'l10', 'streak', 'home', 'road', 'wins', 'seed')})
    bad_season['picture']['East']['playoffs'][0] = poison
    for v in bad_season['leaders'].values():
        v[0].update(name=poison, pos=poison, rank=poison, team=poison, id=poison)
    bad_master = {**master, pid: {**master[pid], 'team': poison, 'overall_rating': poison}}
    page, errs = new_page()
    page.route('**/data/review/day_*.json', serve(bad_day))
    page.route('**/data/review/season_*.json', serve(bad_season))
    page.route('**/data/review/index.json', serve({**idx, 'label': poison, 'days': {**idx['days'], poison: {}}}))
    page.route('**/data/nba_players_master.json', serve(bad_master))
    page.goto(BASE + '/nba/review.html')
    page.wait_for_selector('.tile')
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.inner_text('#dayPanel') and page.inner_text('#caption').endswith('as of unknown'), 'poisoned day renders as text')
    page.locator('button.tile').first.click()
    page.wait_for_function(GD_OPEN)
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and page.locator('.box .card').count() == 2 and poison in page.locator('.box .nm').first.inner_text()
          and poison in page.locator('.box th').last.inner_text() and poison in page.inner_text('.gd-when'), 'poisoned box score and panel render as text')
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
    page.goto(BASE + '/nba/review.html')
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
    page.goto(BASE + '/nba/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("Could not load")')
    page.click('#prevDay')
    page.wait_for_selector('.tile')
    check(not errs, 'missing day file: message, arrows still work')
    page.context.close()
    page, errs = new_page()
    page.route('**/data/review/index.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/nba/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("No ReView data")')
    check(not errs and not page.locator('#dayNav').is_visible(), 'missing index: message, no date controls')
    b.close()
print('\nFAILS:', fails if fails else 'none')
sys.exit(1 if fails else 0)
