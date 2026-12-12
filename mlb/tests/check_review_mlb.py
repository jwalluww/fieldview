"""Playwright check for mlb/review.html and DiamondView's "not in the current lineup" card. Real data, 1280x900 and
1920x1080. Run from the repo root with `python -m http.server 8765` up (or pass a base URL, e.g.
https://fieldviewsports.com: the expected values come from the local data files, so they must match what is deployed).

Data: linescores add up (an unplayed bottom inning is blank), box runs = score, records = a W-L tally of the stored
finals as of each game, standings = a tally of every regular-season final, GB per division, series wins recounted,
a batting row never links to a pure pitcher nor a pitching row (of a player who never batted) to a pure hitter,
index matches the day files.
ReView: defaults, ?view= ?date= ?game= round trips, arrows over every stored day with the day's top 5s recomputed
independently (H, HR, RBI, K, total bases), an extra-innings, a shortened, a doubleheader, a postponed, its makeup
and a World Series game, panel open / close paths / reload, links into DiamondView, standings / postseason / leaders
against the season file, no page scroll / sideways overflow, poisoned strings, missing season / day / index.
DiamondView: ?player= on the field, not in the lineup (a hitter, a pitcher, the two-way player), close paths,
ignored cases, sidebar Off. Google Analytics requests are blocked. Screenshots go to mlb/tests/screens/ (gitignored).
Usage: fieldview_env\\Scripts\\python.exe mlb/tests/check_review_mlb.py [base_url]
"""
import json, os, re, sys
from datetime import date, datetime
from zoneinfo import ZoneInfo
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8765').rstrip('/')
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'screens')
os.makedirs(SHOTS, exist_ok=True)
fails = []
passes = [0]


def check(c, m, quiet=False):
    if c:
        passes[0] += 1
        if not quiet:
            print('PASS ' + m)
    else:
        print('FAIL ' + m)
        fails.append(m)


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


idx = load('mlb/data/review/index.json')
season = load(f'mlb/data/review/season_{idx["season"]}.json')
master = load('mlb/data/mlb_players_master.json')
DATES = sorted(idx['days'])
DAYS = {d: load(f'mlb/data/review/day_{d}.json') for d in DATES}
latest = idx['latest_day']
games = sorted(((d, g) for d in DATES for g in DAYS[d]['games']), key=lambda t: (t[1]['start'], t[1]['id']))

NOSCROLL = ('document.documentElement.scrollHeight <= innerHeight && document.body.scrollHeight <= innerHeight'
            ' && document.documentElement.scrollWidth <= innerWidth && document.body.scrollWidth <= innerWidth')
NOHSCROLL = ('[...document.querySelectorAll("#dayPanel, #seasonBody, #gameDetail, .gd-body, .score-wrap")]'
             '.every(e => e.scrollWidth <= e.clientWidth + 1)')
GD_OPEN = 'document.body.classList.contains("game-open")'
DAY_BTN, SEASON_BTN = '#viewSeg [data-view="day"]', '#viewSeg [data-view="season"]'
VISIBLE = ('() => Object.fromEntries(["dayPanel", "seasonPanel", "dayNav", "caption"].map(id => '
           '[id, document.getElementById(id).getClientRects().length > 0]))')
DAY_ONLY = {'dayPanel': True, 'seasonPanel': False, 'dayNav': True, 'caption': True}
CATS = ['h', 'hr', 'rbi', 'k', 'tb']
COMBO = """() => Object.fromEntries([...document.querySelectorAll('.combo .card')].map(c => [c.dataset.cat,
    [...c.querySelectorAll('.row')].map(r => [r.querySelector('.nm').textContent, +r.querySelector('.val').textContent])]))"""
SORT = """lists => Object.fromEntries(Object.entries(lists).map(([k, v]) => [k, v.sort((a, b) => b[1] - a[1]
    || a[0].localeCompare(b[0])).slice(0, 5)]))"""
BOXES = """() => [...document.querySelectorAll('.box .card')].map(c => [c.dataset.side,
    [...c.querySelectorAll('table')].map(t => [t.dataset.section, [...t.querySelectorAll('tr')].slice(1).map(tr => [
      tr.querySelector('.nm').textContent, tr.querySelector('.ovr').textContent,
      (tr.querySelector('a.plink') || { getAttribute: () => null }).getAttribute('href'),
      [...tr.querySelectorAll('td')].slice(1).map(e => e.textContent)])])])"""
BAT_COLS = ['AB', 'R', 'H', '2B', '3B', 'HR', 'RBI', 'BB', 'K', 'AVG', 'OBP', 'SLG']
PIT_COLS = ['IP', 'H', 'R', 'ER', 'BB', 'K', 'HR', 'PC-ST', 'ERA']


def long_date(d):
    x = date.fromisoformat(d)
    return f'{x:%a}, {x:%b} {x.day}, {x.year}'


def as_of(stamp):
    x = datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(ZoneInfo('America/Chicago'))
    return f'{x:%b} {x.day}, {x.year}'


def final_label(g):
    return 'Final' if g['innings'] == 9 else f'F/{g["innings"]}'


def num(v):
    return int(v) if v is not None and v.lstrip('-').isdigit() else None


def candidates(data):
    """Independent of the page: each athlete's day totals per category (both games of a doubleheader)."""
    totals = {c: {} for c in CATS}
    for g in data['games']:
        for side in ('home', 'away'):
            for section in ('batting', 'pitching'):
                labels = data['box_labels'][section]
                for r in g['box'][side][section]:
                    if not r['stats']:
                        continue
                    get = lambda col: num(r['stats'][labels.index(col)])
                    if section == 'batting':
                        vals = {'h': get('H'), 'hr': get('HR'), 'rbi': get('RBI')}
                        parts = [get('H'), get('2B'), get('3B'), get('HR')]
                        vals['tb'] = None if None in parts else parts[0] + parts[1] + 2 * parts[2] + 3 * parts[3]
                    else:
                        vals = {'k': get('K')}
                    for c, v in vals.items():
                        if v is not None:
                            e = totals[c].setdefault(r['id'], [r['name'], 0])
                            e[1] += v
    return {c: [e for e in d.values() if e[1] > 0] for c, d in totals.items()}


def mp(pid):
    return master.get(str(pid)) if pid is not None else None


def href_of(pid):
    m = mp(pid)
    return f'diamond-view.html?team={m["team_abbr"]}&player={m["player_id"]}' if m else None


def chip_of(pid):
    m = mp(pid)
    return str(round(m['overall_rating'])) if m and m.get('overall_rating') is not None else ''


# ------------------------------------------------------------ data
bad_line, bad_runs, bad_rec, bad_cross = [], [], [], []
tally, rs, ra = {}, {}, {}
batted = {r['id'] for _, g in games for s in g['box'].values() for r in s['batting'] if r['pos'] != 'P'}
for d, g in games:
    for side in ('away', 'home'):
        t, line = g[side], g['linescore'][side]['innings']
        if sum(x or 0 for x in line) != t['score'] or None in line[:-1] or (side == 'away' and None in line):
            bad_line.append(g['id'])
        ri = DAYS[d]['box_labels']['batting'].index('R')
        if sum(num(r['stats'][ri]) or 0 for r in g['box'][side]['batting'] if r['stats']) != t['score']:
            bad_runs.append(g['id'])
        w, l = tally.get(t['team'], (0, 0))
        if g['stage'] == 'regular':
            w, l = (w + 1, l) if t['winner'] else (w, l + 1)
            tally[t['team']] = (w, l)
            other = g['home' if side == 'away' else 'away']['score']
            rs[t['team']] = rs.get(t['team'], 0) + t['score']
            ra[t['team']] = ra.get(t['team'], 0) + other
        if t['record'] != f'{w}-{l}':
            bad_rec.append((g['id'], t['team']))
        for r in g['box'][side]['batting']:
            if (mp(r['player_id']) or {}).get('player_type') == 'pitcher' and r['pos'] != 'P':
                bad_cross.append((g['id'], r['name'], 'batting'))
        for r in g['box'][side]['pitching']:
            if (mp(r['player_id']) or {}).get('player_type') == 'batter' and r['id'] not in batted:
                bad_cross.append((g['id'], r['name'], 'pitching'))
check(not bad_line, f'linescores add up to the score, blanks only for an unplayed bottom inning {bad_line[:5]}')
check(not bad_runs, f'box score runs = the score {bad_runs[:5]}')
check(not bad_rec, f'records = a W-L tally of the stored finals as of each game {bad_rec[:5]}')
check(not bad_cross, f'no cross-match between hitters and pitchers {bad_cross[:5]}')
check(len({g['id'] for _, g in games}) == len(games), f'{len(games)} stored games, no duplicates')
check(len(season['standings']) == 30 and all((r['wins'], r['losses'], r['rs'], r['ra']) == (*tally[r['team']], rs[r['team']], ra[r['team']])
      for r in season['standings']), 'standings W / L / RS / RA = a tally of every regular-season final')
divs = {}
for r in season['standings']:
    divs.setdefault(r['division'], []).append(r)
check(len(divs) == 6 and all(len(v) == 5 and all(r['gb'] == ((v[0]['wins'] - r['wins']) + (r['losses'] - v[0]['losses'])) / 2 for r in v)
      for v in divs.values()), '6 divisions of 5, GB computed per division')
by_id = {g['id']: g for _, g in games}
rounds = season['postseason']['rounds']
ok = True
for rnd in rounds:
    for s in rnd['series']:
        wins = {t: sum(1 for i in s['games'] for side in ('home', 'away') if by_id[i][side]['team'] == t and by_id[i][side]['winner']) for t in s['teams']}
        ok = ok and wins == s['wins'] and s['winner'] == max(wins, key=wins.get)
check(ok and [r['stage'] for r in rounds] == ['wild_card', 'ds', 'cs', 'ws'] and [len(r['series']) for r in rounds] == [4, 4, 2, 1],
      'postseason: 4 + 4 + 2 + 1 series, wins recounted from the games')
check(sum(len(s['games']) for r in rounds for s in r['series']) == sum(g['stage'] != 'regular' for _, g in games), 'every postseason game is in a series')
check(all(idx['days'][d]['final'] == len(DAYS[d]['games']) and idx['days'][d]['postponed'] == len(DAYS[d].get('postponed') or []) for d in DATES)
      and latest == max(d for d in DATES if DAYS[d]['games'] and not DAYS[d].get('partial')), 'index matches the day files')

# the games the page checks use
extra_d, extra_g = max(games, key=lambda t: t[1]['innings'])
short_d, short_g = next((d, g) for d, g in games if g['innings'] < 9)
ws_d, ws_g = [t for t in games if t[1]['stage'] == 'ws'][-1]
dh_d, dh_pair = None, None
for d in DATES:
    pairs = {}
    for g in DAYS[d]['games']:
        pairs.setdefault((g['home']['team'], g['away']['team']), []).append(g)
    found = [v for v in pairs.values() if len(v) == 2 and (v[0]['note'] or '').startswith('Doubleheader')]
    if found:
        dh_d, dh_pair = d, found[0]
        break
MONTHS = dict(Jan=1, Feb=2, Mar=3, Apr=4, May=5, Jun=6, Jul=7, Aug=8, Sep=9, Oct=10)


def makeup_of():
    """(postponed day, entry, makeup day, makeup game): a postponement whose note names a date with that game."""
    for d in DATES:
        for x in DAYS[d].get('postponed') or []:
            m = re.search(r'Makeup (?:date|on) (\w{3})\w*\.? (\d+)', x['note'] or '')
            if m and m.group(1) in MONTHS:
                md = f'{idx["season"]}-{MONTHS[m.group(1)]:02d}-{int(m.group(2)):02d}'
                for g in (DAYS.get(md) or {}).get('games', []):
                    if {g['home']['team'], g['away']['team']} == {x['home']['team'], x['away']['team']}:
                        return d, x, md, g


ppd_d, ppd, mk_d, mk_g = makeup_of()
check(mk_g['id'] != ppd['id'], f'{ppd_d} postponement ({ppd["note"]}) made up {mk_d} under a new id')
canc = next((d for d in DATES if any(x['status'] == 'Canceled' for x in DAYS[d].get('postponed') or [])), None)

with sync_playwright() as p:
    b = p.chromium.launch()

    def new_page(w=1280, h=900):
        ctx = b.new_context(viewport={'width': w, 'height': h})
        ctx.route(re.compile(r'googletagmanager|google-analytics'), lambda r: r.abort())
        page = ctx.new_page()
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        return page, errs

    for vw, vh in ((1280, 900), (1920, 1080)):
        w = f'{vw}'
        page, errs = new_page(vw, vh)

        def go(q=''):
            page.goto(BASE + '/mlb/review.html' + q)
            page.wait_for_selector('#seasonBody > *' if 'view=season' in q else '.tile, #dayPanel .msg')
            page.wait_for_load_state('networkidle')

        go()
        check(f'view=day&date={latest}' in page.url and page.input_value('#datePick') == latest and page.evaluate(VISIBLE) == DAY_ONLY,
              f'{w}: defaults to the Day view, {latest} (the World Series final)')
        check(page.inner_text('#caption') == f'{long_date(latest)}, as of {as_of(DAYS[latest]["fetched_at"])}', f'{w}: caption "{page.inner_text("#caption")}"')
        check(latest == ws_d and 'World Series - Game' in page.inner_text('#dayPanel .strip'), f'{w}: latest day is the World Series game')
        check(page.is_disabled('#nextDay') and not page.is_disabled('#prevDay'), f'{w}: no next day after the last one')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: day view: no page scroll, no sideways overflow')
        page.screenshot(path=os.path.join(SHOTS, f'review_day_{w}.png'))

        # arrows over every stored day, top 5s recomputed
        go(f'?date={DATES[0]}')
        wrong = []
        for i, d in enumerate(DATES):
            page.wait_for_function('d => document.getElementById("caption").textContent.startsWith(d)', arg=long_date(d))
            want = page.evaluate(SORT, candidates(DAYS[d]))
            got = page.evaluate(COMBO)
            tiles = page.locator('.strip .tile').count()
            n = len(DAYS[d]['games']) + len(DAYS[d].get('postponed') or []) + len(DAYS[d].get('pending') or [])
            if got != want or tiles != n:
                wrong.append((d, got != want, tiles, n))
            if i < len(DATES) - 1:
                page.click('#nextDay')
        check(not wrong, f'{w}: arrows reach all {len(DATES)} stored days; tiles and top 5s match {wrong[:3]}')

        # special games
        go(f'?date={extra_d}&game={extra_g["id"]}')
        page.wait_for_function(GD_OPEN)
        heads = page.locator('.line th').all_inner_texts()
        check(heads[1:-3] == [str(i + 1) for i in range(extra_g['innings'])] and heads[-3:] == ['R', 'H', 'E']
              and page.locator(f'.tile[data-game="{extra_g["id"]}"] .t-status').inner_text().upper() == f'F/{extra_g["innings"]}',
              f'{w}: extra innings ({extra_d}, {final_label(extra_g)}): {extra_g["innings"]} inning columns + R H E')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: extra-innings panel: no scroll / overflow')
        page.screenshot(path=os.path.join(SHOTS, f'review_extra_{w}.png'))
        go(f'?date={short_d}&game={short_g["id"]}')
        page.wait_for_function(GD_OPEN)
        check(page.locator(f'.tile[data-game="{short_g["id"]}"] .t-status').inner_text().upper() == final_label(short_g)
              and len(page.locator('.line th').all_inner_texts()) == 1 + short_g['innings'] + 3, f'{w}: shortened game ({short_d}, {final_label(short_g)})')
        go(f'?date={dh_d}')
        a, c = sorted(dh_pair, key=lambda g: g['start'])
        order = page.evaluate('() => [...document.querySelectorAll(".strip .tile[data-game]")].map(t => t.dataset.game)')
        check(order.index(a['id']) < order.index(c['id']) and all(page.locator(f'.tile[data-game="{g["id"]}"] .t-note').inner_text() == g['note'] for g in (a, c)),
              f'{w}: doubleheader {dh_d} {a["away"]["team"]}@{a["home"]["team"]}: two tiles in start order with ESPN\'s notes')
        go(f'?date={ppd_d}')
        tile = page.locator('.strip .tile.ppd').filter(has_text=ppd['note'])
        check(tile.count() == 1 and 'PPD' in tile.inner_text().upper() and tile.locator('.pts').all_inner_texts() == ['', ''],
              f'{w}: postponed game {ppd_d}: muted PPD tile, no score')
        go(f'?date={mk_d}')
        check(page.locator(f'button.tile[data-game="{mk_g["id"]}"]').count() == 1, f'{w}: ... its makeup is a final on {mk_d}')
        if canc:
            go(f'?date={canc}')
            check('CANCELED' in page.inner_text('.strip .tile.ppd').upper(), f'{w}: canceled game {canc} says Canceled')

        # World Series panel
        go(f'?date={ws_d}&game={ws_g["id"]}')
        page.wait_for_function(GD_OPEN)
        gd = page.inner_text('#gameDetail')
        check(ws_g['note'] in gd and ws_g['series'] in gd, f'{w}: WS panel shows "{ws_g["note"]}" and "{ws_g["series"]}"')
        dec = {e: page.locator(f'.decisions [data-dec="{e}"]').inner_text() for e in ('W', 'L') if page.locator(f'.decisions [data-dec="{e}"]').count()}
        check(all(ws_g['decisions'][k]['name'] in dec.get(k, '') for k in ('W', 'L')), f'{w}: W / L line {dec}')
        labels = DAYS[ws_d]['box_labels']
        shown = page.evaluate(BOXES)
        want = [[side, [[sec, [[r['name'], chip_of(r['player_id']), href_of(r['player_id']),
                               [r['stats'][labels[sec].index(c)] if r['stats'] else '—' for c in cols]] for r in ws_g['box'][side][sec]]]
                        for sec, cols in (('batting', BAT_COLS), ('pitching', PIT_COLS))]] for side in ('away', 'home')]
        check(shown == want, f'{w}: box score (away first): every row, rating chip, link and cell')
        check(page.locator('#scoringSec tr.play').count() == len(ws_g['scoring']) and page.locator('.statrow').count() == 7, f'{w}: scoring summary and team stats')
        check(page.locator('#hlSec').count() == (1 if ws_g['highlights'] else 0) and page.locator('.hl').count() == len(ws_g['highlights']), f'{w}: highlights only when present')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: panel: no page scroll, no sideways overflow')
        page.screenshot(path=os.path.join(SHOTS, f'review_panel_{w}.png'))
        page.reload()
        page.wait_for_function(GD_OPEN)
        check(f'game={ws_g["id"]}' in page.url and ws_g['note'] in page.inner_text('.gd-when'), f'{w}: reload reopens ?game=')
        for how in ('back', 'x', 'esc', 'outside', 'tile'):
            if not page.evaluate(GD_OPEN):
                page.click(f'.tile[data-game="{ws_g["id"]}"]')
            if how == 'back':
                page.click('.gd-back')
            elif how == 'x':
                page.click('.gd-close')
            elif how == 'esc':
                page.keyboard.press('Escape')
            elif how == 'outside':
                page.click('header.header .logo + .header-divider', force=True, position={'x': 0, 'y': 2})
            else:
                page.click(f'.tile[data-game="{ws_g["id"]}"]')
            check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: panel closes by {how}')
        go(f'?date=2026-01-02')
        check('No games stored' in page.inner_text('#dayPanel'), f'{w}: a date without games says so')

        # season view
        go('?view=season')
        check(page.evaluate(VISIBLE) == {'dayPanel': False, 'seasonPanel': True, 'dayNav': False, 'caption': False}, f'{w}: ?view=season')
        for league in ('AL', 'NL'):
            page.click(f'[data-league-btn="{league}"]')
            got = page.evaluate('() => [...document.querySelectorAll("#seasonBody .card")].map(c => [c.dataset.div, [...c.querySelectorAll("tr[data-team]")].map(tr => [tr.dataset.team, ...[...tr.querySelectorAll("td")].slice(2, 6).map(e => e.textContent)])])')
            want = [[d, [[r['team'], str(r['wins']), str(r['losses']), f'{r["pct"]:.3f}'.lstrip('0'), f'{r["gb"]:.1f}' if r['gb'] else '—'] for r in rows]]
                    for d, rows in divs.items() if rows[0]['league'] == league]
            check(got == want and len(got) == 3, f'{w}: {league} standings = the season file (3 divisions)')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: {league} standings: no scroll / overflow')
        page.screenshot(path=os.path.join(SHOTS, f'review_standings_{w}.png'))
        page.click('[data-tab="postseason"]')
        order = page.evaluate('() => [...document.querySelectorAll("[data-round]")].map(e => [e.dataset.round, e.querySelectorAll(".series").length, e.querySelectorAll("button.g-row").length])')
        check(order == [[r['stage'], len(r['series']), len(r['matches'])] for r in rounds], f'{w}: postseason rounds in order with every game {order}')
        champ = rounds[-1]['series'][0]
        check(f'{champ["winner"]} won {champ["wins"][champ["winner"]]}' in page.inner_text('[data-round="ws"] .res >> nth=0'), f'{w}: World Series result')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: postseason: no scroll / overflow')
        page.screenshot(path=os.path.join(SHOTS, f'review_post_{w}.png'))
        first = rounds[0]['matches'][0]
        page.click(f'button[data-open="{first["id"]}"]')
        page.wait_for_function(GD_OPEN)
        check(f'date={first["date"]}' in page.url and f'game={first["id"]}' in page.url and page.evaluate(VISIBLE) == DAY_ONLY,
              f'{w}: a series game opens that day and the game')
        page.keyboard.press('Escape')
        page.click(SEASON_BTN)
        page.click('[data-tab="leaders"]')
        got = page.evaluate('() => Object.fromEntries([...document.querySelectorAll("#seasonBody [data-cat]")].map(c => [c.dataset.cat, [...c.querySelectorAll(".row .nm")].map(e => e.textContent)]))')
        check(got == {k: [r['name'] for r in v['rows']] for k, v in season['leaders'].items()} and len(got) >= 6, f'{w}: {len(got)} leader lists = the season file')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: leaders: no scroll / overflow')
        page.screenshot(path=os.path.join(SHOTS, f'review_leaders_{w}.png'))
        check(not errs, f'{w}: no page errors {errs}')

        # ------------------------------------------------ DiamondView
        dv = BASE + '/mlb/diamond-view.html'
        state = """() => ({ open: document.body.classList.contains('sb-open'), url: location.search,
            name: (document.querySelector('#playerSidebar .sb-name') || {}).textContent || '',
            note: (document.querySelector('#playerSidebar .sb-bench-note') || {}).textContent || '',
            subs: document.querySelectorAll('#playerSidebar .sb-sub, #playerSidebar .sort-toggle, #playerSidebar .sb-cmp-actions').length,
            adv: document.querySelectorAll('#playerSidebar .sb-section').length,
            selected: document.querySelectorAll('.player-card.selected').length })"""

        def visit(q):
            page.goto(dv + q)
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            return page.evaluate(state)

        def closed():
            st = page.evaluate(state)
            return not st['open'] and 'player=' not in st['url']

        visit('?team=LAD')
        check(page.locator('a.view-btn[href="review.html"]').count() == 1, f'{w}: DiamondView header ReView link')
        # a link from the World Series box score into DiamondView, on the field
        team = ws_g['home']['team']
        visit(f'?team={team}')
        on = page.evaluate('ZONE_ORDER.map(z => getStarter(z)).filter(Boolean).map(p => String(p.id))')
        linked = [r for r in ws_g['box']['home']['batting'] + ws_g['box']['away']['batting'] if str(r['player_id']) in on]
        go(f'?date={ws_d}&game={ws_g["id"]}')
        page.wait_for_function(GD_OPEN)
        with page.expect_navigation():
            page.click(f'.box a.plink[href="{href_of(linked[0]["player_id"])}"]')
        page.wait_for_selector('body.sb-open')
        s = page.evaluate(state)
        check(mp(linked[0]['player_id'])['name'] in s['name'] and s['note'] == '' and s['subs'] > 0 and s['selected'] == 1,
              f'{w}: link from the box score, {linked[0]["name"]} on the field: normal sidebar')

        cases = []
        for tm in ('TB', 'NYY', 'LAD'):
            visit(f'?team={tm}')
            on = page.evaluate('ZONE_ORDER.map(z => getStarter(z)).filter(Boolean).map(p => String(p.id))')
            mine = [p for p in master.values() if p['team_abbr'] == tm and str(p['player_id']) not in on]
            if tm == 'TB':
                cases.append((tm, next(p for p in mine if p['player_type'] == 'batter' and (p['batting_stats'] or {}).get('plateAppearances')), 'hitter'))
            elif tm == 'NYY':
                cases.append((tm, next(p for p in mine if p['player_type'] == 'pitcher' and p['pitching_stats']), 'pitcher'))
            else:
                two = next(p for p in master.values() if p['player_type'] == 'two_way')
                cases.append((two['team_abbr'], two, 'two-way player' + ('' if str(two['player_id']) not in on else ' (on the field)')))
        for tm, pl, kind in cases:
            pid = str(pl['player_id'])
            q = f'?team={tm}&player={pid}'
            s = visit(q)
            if 'on the field' in kind:
                check(s['open'] and s['note'] == '' and s['selected'] == 1, f'{w} {tm}: {kind} {pl["name"]}: normal sidebar')
                continue
            check(s['open'] and pl['name'] in s['name'] and s['note'] == 'Not in the current lineup', f'{w} {tm}: {kind} {pl["name"]}: "{s["note"]}"')
            check(s['subs'] == 0 and s['selected'] == 0 and f'player={pid}' in s['url'] and page.evaluate(NOSCROLL),
                  f'{w} {tm}: no substitutes, no card selected, ?player= kept, no page scroll')
            if 'two-way' in kind:
                text = page.inner_text('#playerSidebar').upper()
                check('BATTING' in text and 'PITCHING' in text, f'{w}: two-way card shows batting and pitching')
            page.screenshot(path=os.path.join(SHOTS, f'diamond_bench_{tm}_{w}.png'))
            page.click('#playerSidebar .sb-close')
            check(closed(), f'{w} {tm}: x closes and clears ?player=')
            visit(q)
            page.keyboard.press('Escape')
            check(closed(), f'{w} {tm}: Esc closes and clears ?player=')
            visit(q)
            page.locator('.court-canvas').click(position={'x': 8, 'y': 8})
            check(closed(), f'{w} {tm}: empty-field click closes and clears ?player=')
            visit(q)
            page.locator('#playersLayer .player-card[data-pos="SS"] .player-dot').click()
            s = page.evaluate(state)
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1 and f'player={pid}' not in s['url'], f'{w} {tm}: clicking a starter shows the normal sidebar')
            visit(q)
            page.evaluate("selectTeam(currentTeam === 'BOS' ? 'CHC' : 'BOS')")
            page.wait_for_timeout(400)
            check(closed(), f'{w} {tm}: team switch closes and clears ?player=')
        hitter = str(cases[0][1]['player_id'])
        check(not visit(f'?team=BOS&player={hitter}')['open'], f"{w}: another team's player ignored")
        check(not visit('?team=TB&player=nope')['open'], f'{w}: unknown id ignored')
        page.evaluate("localStorage.setItem('fieldview_mlb_sidebar', 'off')")
        check(not visit(f'?team=TB&player={hitter}')['open'], f'{w}: sidebar Off: ignored')
        page.evaluate("localStorage.removeItem('fieldview_mlb_sidebar')")

        page.goto(BASE + '/index.html?sport=mlb')
        page.wait_for_load_state('networkidle')
        check(page.get_attribute('#tableCard', 'href') == 'mlb/review.html' and 'Box Scores' in page.text_content('#reviewFeatures'), f'{w}: home page MLB ReView card')
        check(not errs, f'{w}: no page errors on DiamondView / home {errs}')
        page.context.close()

    serve = lambda body: (lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(body)))

    # poisoned data everywhere
    poison = '<img src=x onerror=window.__pwn=1>'
    clean = 'window.__pwn === undefined && !document.querySelector("img[src=x]")'
    side = lambda team: {'team': team, 'name': poison, 'score': poison, 'winner': True, 'record': poison}
    pid = next(iter(master))
    row = lambda p: {'id': poison, 'player_id': p, 'name': poison, 'pos': poison, 'sub': True, 'decision': poison, 'stats': ['9' + poison] * 14}
    rows = [row(q) for q in (None, '__proto__', poison, pid)]
    who = {'id': poison, 'player_id': poison, 'name': poison, 'record': poison}
    line = {'innings': [poison], 'R': poison, 'H': poison, 'E': poison}
    block = {'batting': {'hits': poison, 'homeRuns': poison}, 'fielding': {'errors': poison}}
    bad_day = {'season': idx['season'], 'date': latest, 'fetched_at': poison,
               'box_labels': {'batting': DAYS[latest]['box_labels']['batting'] + [poison], 'pitching': DAYS[latest]['box_labels']['pitching'] + [poison]},
               'games': [{'id': 'x1"' + poison, 'start': poison, 'status': poison, 'innings': poison, 'stage': poison, 'note': poison, 'series': poison,
                          'neutral': True, 'venue': poison, 'home': side('TB<b>'), 'away': side(poison), 'linescore': {'home': line, 'away': line},
                          'decisions': {'W': who, 'L': who, 'S': who, 'H': [who], 'BS': [who]}, 'team_stats': {'home': block, 'away': {}},
                          'box': {'home': {'batting': rows, 'pitching': rows}, 'away': {'batting': rows, 'pitching': []}},
                          'scoring': [{'inning': poison, 'half': poison, 'team': poison, 'text': poison, 'away': poison, 'home': poison}],
                          'highlights': [{'title': poison, 'thumbnail': 'javascript:alert(1)', 'url': 'javascript:alert(1)'},
                                         {'title': poison, 'thumbnail': 'https://x.invalid/"' + poison, 'url': 'https://x.invalid/"' + poison}]}],
               'postponed': [{'id': poison, 'start': poison, 'status': poison, 'note': poison, 'home': {'team': poison}, 'away': {'team': poison}}]}
    bad_season = json.loads(json.dumps(season))
    bad_season.update(label=poison, standings_updated=poison, leaders_updated=poison)
    for r in bad_season['standings']:
        r.update({k: poison for k in ('name', 'l10', 'streak', 'home', 'road', 'clincher')})
    for r in bad_season['postseason']['rounds']:
        r['label'] = poison
        for m in r['matches']:
            m.update(home=poison, away=poison, hs=poison, innings=poison, date=poison)
        for s in r['series']:
            s.update(teams=[poison, poison], winner=poison)
    for v in bad_season['leaders'].values():
        v['label'] = poison
        v['rows'][0].update(name=poison, pos=poison, rank=poison, team=poison, player_id=poison)
    bad_master = {**master, pid: {**master[pid], 'team_abbr': poison, 'overall_rating': 80}}
    page, errs = new_page()
    page.route('**/data/review/day_*.json', serve(bad_day))
    page.route('**/data/review/season_*.json', serve(bad_season))
    page.route('**/data/review/index.json', serve({**idx, 'days': {**idx['days'], poison: {}}}))
    page.route('**/data/mlb_players_master.json', serve(bad_master))
    page.goto(BASE + '/mlb/review.html')
    page.wait_for_selector('.tile')
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.inner_text('#dayPanel') and page.inner_text('#caption').endswith('as of unknown'), 'poisoned day renders as text')
    page.locator('button.tile').first.click()
    page.wait_for_function(GD_OPEN)
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and all(poison in page.inner_text(sel) for sel in ('.box', '#scoringSec', '.gd-when', '.decisions', '.line')),
          'poisoned panel (box, scoring, header, decisions, linescore) renders as text')
    check(page.locator('.hl').count() == 1, 'non-https highlight URL dropped')
    page.keyboard.press('Escape')
    page.click(SEASON_BTN)
    for tab in ('standings', 'postseason', 'leaders'):
        page.click(f'[data-tab="{tab}"]')
        page.wait_for_timeout(300)
        check(page.evaluate(clean) and poison in page.inner_text('#seasonBody'), f'poisoned {tab} tab renders as text')
    check(not errs, f'poisoned data: no page errors {errs}')
    page.context.close()

    # missing season file: the day view still works
    page, errs = new_page()
    page.route('**/data/review/season_*.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/mlb/review.html')
    page.wait_for_selector('.tile')
    for tab in ('standings', 'postseason', 'leaders'):
        page.click(SEASON_BTN)
        page.click(f'[data-tab="{tab}"]')
        check('No data' in page.inner_text('#seasonBody'), f'missing season file: {tab} message')
    page.click(DAY_BTN)
    check(page.locator('button.tile').count() == len(DAYS[latest]['games']) and not errs, f'missing season file: day view renders {errs}')
    check(page.locator('header.header').get_by_text('Credits').count() >= 1, 'Credits & disclaimer link in header')
    page.context.close()
    # an early season: a season file with leaders only
    page, errs = new_page()
    page.route('**/data/review/season_*.json', serve({'season': idx['season'], 'label': '2027', 'leaders': season['leaders'], 'leaders_source': 'computed'}))
    page.goto(BASE + '/mlb/review.html?view=season')
    page.wait_for_selector('#seasonBody .msg')
    check('No data' in page.inner_text('#seasonBody'), 'season file without standings: message')
    page.click('[data-tab="postseason"]')
    check('not started' in page.inner_text('#seasonBody'), '... postseason: not started')
    page.click('[data-tab="leaders"]')
    check('counted by FieldView' in page.inner_text('#seasonBody') and not errs, '... computed leaders say so')
    page.context.close()
    page, errs = new_page()
    page.route(f'**/data/review/day_{latest}.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/mlb/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("Could not load")')
    page.click('#prevDay')
    page.wait_for_selector('.tile')
    check(not errs, 'missing day file: message, arrows still work')
    page.context.close()
    page, errs = new_page()
    page.route('**/data/review/index.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/mlb/review.html')
    page.wait_for_selector('#dayPanel .msg:has-text("No ReView data")')
    check(not errs and not page.locator('#dayNav').is_visible(), 'missing index: message, no date controls')
    b.close()
print(f'\n{passes[0]} passed, {len(fails)} failed')
print('FAILS:', fails if fails else 'none')
sys.exit(1 if fails else 0)
