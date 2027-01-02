"""Playwright check for nfl/review.html (run from the repo root with `python -m http.server 8765` up).
Real data, 1280x900 and 1920x1080: default view / week, Week | Season toggle and ?view= round trip, week select only
in Week view, week switch, no page scroll (panels scroll inside), combined weekly leaders recomputed independently,
game panel (open / tile / Back / x / Esc / click-out / switch / ?game= reload; full width under 800px), player box
score tables against the week files, the four Season tabs against the data files, leader and draft links into
FormationView, outside links.
Total TD: every stored week's touchdown plays parse and agree with the TD counts on the rushing / receiving leader lines.
FormationView ?player= for a leader who is not on the field (the "not in the lineup" sidebar).
Playoff odds tab: 16 + 16 rows, every percentage against the odds file, biggest games, draft position, missing file,
poisoned strings, games_left 0, no page scroll.
Plus: simulated partial weeks and postseason rounds (route interception), a game with no box score,
escapeHtml poisoning, missing season file, credits link.
Screenshots go to nfl/tests/screens/review_* (gitignored).
Usage: fieldview_env\\Scripts\\python.exe nfl/tests/check_review.py [base_url]
"""
import json, os, re, sys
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


NOSCROLL = ('document.documentElement.scrollHeight <= innerHeight && document.body.scrollHeight <= innerHeight'
            ' && document.documentElement.scrollWidth <= innerWidth && document.body.scrollWidth <= innerWidth')
# panels never overflow sideways; each leader card stays inside the week panel
NOHSCROLL = ('[...document.querySelectorAll("#weekPanel, #seasonBody, #gameDetail, .gd-body, .score-wrap, .tables .card, .box .card")]'
             '.every(e => e.scrollWidth <= e.clientWidth + 1)')
SIDEBAR = ("() => { const s = document.getElementById('playerSidebar'); "
           "return { open: s.classList.contains('open'), text: s.innerText } }")
GD_OPEN = 'document.body.classList.contains("game-open")'
SEASON_BTN, WEEK_BTN = '#viewSeg [data-view="season"]', '#viewSeg [data-view="week"]'
VISIBLE = ('() => Object.fromEntries(["weekPanel", "seasonPanel", "weekSel", "caption"].map(id => '
           '[id, document.getElementById(id).getClientRects().length > 0]))')
CATS = ['passing', 'rushing', 'receiving', 'defensive', 'interceptions', 'fumbles']
# every box table as shown: [team, category, labels, [[name, madden chip, href, stats...]]]
BOXES = """() => [...document.querySelectorAll('.box .card')].map(c => [c.dataset.team, c.dataset.cat,
    [...c.querySelectorAll('th')].slice(1).map(e => e.textContent),
    [...c.querySelectorAll('tr')].slice(1).map(r => ({ name: r.querySelector('.nm').textContent,
      ovr: r.querySelector('.ovr').textContent, href: (r.querySelector('a.plink') || { getAttribute: () => null }).getAttribute('href'),
      stats: [...r.querySelectorAll('td')].slice(1).map(e => e.textContent) }))])"""

idx = load('nfl/data/review/index.json')
season = load(f'nfl/data/review/season_{idx["season"]}.json')
draft = load('nfl/data/draft_order.json')
odds = load(f'nfl/data/review/odds_{idx["season"]}.json')
current = idx['current_week']
cur = max(n for n in idx['weeks'] if n <= 18 and str(n) not in idx.get('partial_weeks', {}))
ROUND_NAMES = {19: 'Wild Card', 20: 'Divisional', 21: 'Conference Championships', 22: 'Super Bowl'}


def week_label(n):
    return ROUND_NAMES.get(n, f'Week {n}')


def wait_for_week(page, n):
    page.wait_for_function('(label) => document.getElementById("caption").textContent.includes(label + ", as of")'
                           ' || document.getElementById("caption").textContent.includes(label + " so far, as of")',
                           arg=week_label(n))


AFC = set('BUF MIA NE NYJ BAL CIN CLE PIT HOU IND JAX TEN DEN KC LAC LV'.split())


def pct(v):
    n = int(v * 100 + 0.5)
    return '>99%' if n >= 100 else '<1%' if n <= 0 else f'{n}%'


def rec(r):
    return '-'.join(map(str, r if r[2] else r[:2]))


ODDS_ROWS = ('sel => [...document.querySelectorAll(sel + " tr[data-team]")].map(r => [r.dataset.team, '
             '...[...r.querySelectorAll("td")].slice(1).map(d => d.textContent)])')


def check_odds(page, o, label):
    for c in ('AFC', 'NFC'):
        teams = sorted((t for t in o['teams'] if (t['team'] in AFC) == (c == 'AFC')),
                       key=lambda t: (-t['playoffs'], -t['sb'], t['team']))
        want = [[t['team'], rec(t['record']), *(pct(t[k]) for k in ('playoffs', 'division', 'bye', 'conf', 'sb'))] for t in teams]
        got = page.evaluate(ODDS_ROWS, f'#seasonBody [data-conf="{c}"]')
        check(len(got) == 16 and got == want, f'{label}: {c} 16 teams, order and percentages match the file')
    top = sorted(o['teams'], key=lambda t: t['pick_mean'])[:10]
    want = [[t['team'], rec(t['record']), f'{t["pick_mean"]:.1f}', pct(t['pick_first']), pct(t['pick_top5'])] for t in top]
    check(page.evaluate(ODDS_ROWS, '#oddsDraft') == want, f'{label}: draft position, 10 rows')
    swing = [t for t in o['teams'] if t['next'] and None not in (t['next']['playoffs_if_win'], t['next']['playoffs_if_loss'])]
    swing.sort(key=lambda t: -abs(t['next']['playoffs_if_win'] - t['next']['playoffs_if_loss']))
    want = [f'{t["team"]} {"vs" if t["next"]["home"] else "at"} {t["next"]["opp"]}: {pct(t["next"]["playoffs_if_win"])} with a win, '
            f'{pct(t["next"]["playoffs_if_loss"])} with a loss' for t in swing[:5]] if o['games_left'] else []
    got = page.locator('#bigGames .row .nm').all_inner_texts()
    check(got == want and page.locator('#bigGames').count() == bool(want), f'{label}: biggest games {got[:1]}')
    text = page.inner_text('#seasonBody').lower()
    check('clinched' not in text and 'eliminated' not in text and f'as of {o["fetched_at"][:10]}' in text
          and 'not betting advice' in text, f'{label}: caption, no clinched / eliminated wording')
week = load(f'nfl/data/review/week_{idx["season"]}_{cur}.json')
n_games = len(week['games']) + len(week.get('pending', []))


def td_plays(g):
    """Independent of the page: a touchdown is a score worth 6+ points."""
    prev = 0
    for p in g['scoring_plays']:
        total = p['away'] + p['home']
        if total - prev >= 6:
            yield p
        prev = total


def scorer(text):
    """Scorer in ESPN's standard wording, plus the one-off formats present in the 2026 data."""
    for pat in (r'lateral to (.+?) for', r'(J\.Gibbs) up the middle', r'^(.+?) -?\d+ (?:Yd|yd) ', r'^(.+?) Fumble Recovery'):
        m = re.search(pat, text)
        if m:
            return 'Jahmyr Gibbs' if m.group(1) == 'J.Gibbs' else m.group(1)


def check_box(page, g, master, label):
    """The panel's box tables against the week file: away/home pairs in category order, every row, link and chip."""
    teams = [g['away']['team'], g['home']['team']]
    data = {(c['team'], c['category']): c for c in g['box']}
    cats = [c for c in CATS if any((t, c) in data for t in teams)]
    shown = page.evaluate(BOXES)
    check([(x[0], x[1]) for x in shown] == [(t, c) for c in cats for t in teams], f'{label}: {len(cats)} categories x 2 teams')
    bad, rows, chips = [], 0, 0
    for team, cat, labels, got in shown:
        c = data.get((team, cat))
        if not c:
            bad += [(team, cat, 'rows without data')] if got else []
            continue
        if labels != c['labels'] or len(got) != len(c['athletes']):
            bad.append((team, cat, labels, len(got)))
        for a, r in zip(c['athletes'], got):
            rows += 1
            m = master.get(a['player_id'] or '')
            ovr = str(m['madden']) if m and m.get('madden') else ''
            chips += bool(ovr)
            href = f'nfl-formation-view.html?team={m["team"]}&player={a["player_id"]}' if m else None
            if (r['name'], r['stats'], r['ovr'], r['href']) != (a['name'], a['stats'], ovr, href):
                bad.append((team, cat, a['name'], r))
    check(rows and not bad, f'{label}: {rows} box rows match the week file ({chips} Madden chips) {bad[:4]}')
    colors = page.evaluate("() => [...document.querySelectorAll('.box .ovr:not(.none)')].every(e => "
                           "{ const d = document.createElement('i'); d.style.color = maddenColor(+e.textContent); return d.style.color === e.style.color })")
    check(colors, f'{label}: chips use maddenColor()')


def expected_leaders(wk):
    out = {k: [] for k in ('pass', 'rush', 'rec', 'sacks', 'tackles')}
    td, yards = {}, {}
    for g in wk['games']:
        for l in g['leaders']:
            m = re.search(r'(-?\d+) YDS', l['line'])
            out[l['cat']].append(float(l['line']) if l['cat'] in ('sacks', 'tackles') else int(m.group(1)))
            if l['cat'] in ('rush', 'rec'):
                yards[l['name']] = yards.get(l['name'], 0) + int(m.group(1))
        for p in td_plays(g):
            n = scorer(p['text'])
            td[n] = td.get(n, 0) + 1
    exp = {k: [float(x) for x in sorted(v, reverse=True)[:5]] for k, v in out.items()}
    ranked = sorted(td, key=lambda n: (-td[n], -yards.get(n, -10 ** 9), n))
    top = ranked[:5]
    exp['td'] = [float(td[n]) for n in top]
    more = [n for n in ranked[5:] if td[n] == td[top[-1]]]  # level with 5th place
    return exp, top, more, td[top[-1]] if top else 0


with sync_playwright() as pw:
    b = pw.chromium.launch()
    for (w, h) in [(1280, 900), (1920, 1080)]:
        page = b.new_page(viewport={'width': w, 'height': h})
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.goto(BASE + '/nfl/review.html')
        page.wait_for_selector('.tile')
        page.wait_for_load_state('networkidle')
        shot = lambda name: page.screenshot(path=os.path.join(SHOTS, f'review_{name}_{w}.png'))
        check(page.evaluate(VISIBLE) == {'weekPanel': True, 'seasonPanel': False, 'weekSel': True, 'caption': True},
              f'{w}: default view is Week only')
        check(page.url.endswith(f'?view=week&week={current}'), f'{w}: URL {page.url.split("?")[1]}')
        check(page.input_value('#weekSel') == str(current), f'{w}: default week is current ({current})')
        cap = page.inner_text('#caption')
        check(cap.endswith(f'as of {idx["last_changed"]}') and week_label(current) in cap, f'{w}: caption "{cap}"')
        page.select_option('#weekSel', str(cur))
        wait_for_week(page, cur)
        check(page.locator('.tile').count() == n_games, f'{w}: {n_games} games in the strip')
        winners = sum(1 for g in week['games'] for s in ('home', 'away') if g[s]['winner'])
        check(page.locator('.tile .t-row.win').count() == winners, f'{w}: {winners} bold winners')
        exp, td_names, td_more, fifth = expected_leaders(week)
        for cat, vals in exp.items():
            got = [float(x) for x in page.locator(f'.combo [data-cat="{cat}"] > .row .val').all_inner_texts()]
            check(got == vals, f'{w}: weekly {cat} top 5 {got}')
        names = page.locator('.combo [data-cat="td"] > .row .nm').all_inner_texts()
        check(names == td_names, f'{w}: Total TD names {names}')
        # players level with 5th place: muted line that expands in place
        more, extra = page.locator('.combo .more'), page.locator('.combo .more-rows .row')
        check(more.count() == (1 if td_more else 0) and page.locator('.combo [data-cat="td"] .more').count() == more.count(),
              f'{w}: tie line only under Total TD ({more.count()})')
        if td_more:
            label = f'+{len(td_more)} more with {fifth} TD'
            check(more.inner_text() == label and not extra.first.is_visible(), f'{w}: "{label}", collapsed')
            more.click()
            got = page.locator('.combo .more-rows .row .nm').all_inner_texts()
            ranks = page.locator('.combo .more-rows .row .rk').all_inner_texts()
            check(extra.first.is_visible() and got == td_more and ranks == [str(6 + i) for i in range(len(td_more))]
                  and more.get_attribute('aria-expanded') == 'true', f'{w}: expands in place {got}')
            links = page.locator('.combo .more-rows a.plink').evaluate_all('e => e.map(a => a.getAttribute("href"))')
            check(links and all(re.match(r'nfl-formation-view\.html\?team=\w+&player=[\w-]+$', x) for x in links),
                  f'{w}: {len(links)} of the extra players link to FormationView')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: expanded, no page scroll / overflow')
            page.locator('.combo [data-cat="td"]').screenshot(path=os.path.join(SHOTS, f'review_td_ties_{w}.png'))
            more.click()
            check(more.inner_text() == label and not extra.first.is_visible(), f'{w}: collapses again')
            more.click()
            href = page.locator('.combo .more-rows a.plink').first.get_attribute('href')
            with page.expect_navigation():
                page.locator('.combo .more-rows a.plink').first.click()
            page.wait_for_selector('#playerSidebar.open .sb-name')
            check(href.split('player=')[1] in page.url, f'{w}: extra player link opens his sidebar')
            page.goto(BASE + f'/nfl/review.html?week={cur}')
            page.wait_for_selector('.tile')
            page.wait_for_load_state('networkidle')
        # every stored week: line present exactly when someone is level with 5th place
        wrong = []
        for n in idx['weeks']:
            page.select_option('#weekSel', str(n))
            wait_for_week(page, n)
            lst = page.evaluate(f'(() => {{ const l = weekLeaders(weekCache[{n}]); return [l.td.length, l.td.length ? l.td[l.td.length - 1].v : 0, l.tdMore.length, l.tdMore.every(e => e.v === l.td[4].v)]; }})()')
            text = page.locator('.combo .more').all_inner_texts()
            if text != ([f'+{lst[2]} more with {lst[1]} TD'] if lst[2] else []) or not lst[3]:
                wrong.append((n, lst, text))
        check(not wrong, f'{w}: tie line correct in all {len(idx["weeks"])} weeks {wrong}')
        page.select_option('#weekSel', str(cur))
        wait_for_week(page, cur)
        check(page.evaluate(NOSCROLL), f'{w}: no page scroll')
        check(page.evaluate(NOHSCROLL), f'{w}: no sideways overflow')
        wb = page.locator('#weekPanel').bounding_box()
        check(wb['width'] >= w - 34, f'{w}: Week view is full width ({wb["width"]:.0f}px)')
        last = page.locator('.tile').last.bounding_box()
        check(last['y'] + last['height'] <= wb['y'] + wb['height'], f'{w}: whole scoreboard visible on load')
        fold = page.evaluate("() => { const p = document.getElementById('weekPanel'); return p.scrollHeight - p.clientHeight }")
        print(f'     week panel inner overflow on load: {fold}px')
        shot('week')

        # toggle and ?view= round trip
        page.click(SEASON_BTN)
        check(page.evaluate(VISIBLE) == {'weekPanel': False, 'seasonPanel': True, 'weekSel': False, 'caption': False},
              f'{w}: Season view only, week select and caption hidden')
        check(page.url.endswith(f'?view=season&week={cur}'), f'{w}: URL {page.url.split("?")[1]}')
        sb = page.locator('#seasonPanel').bounding_box()
        check(sb['width'] >= w - 34 and sb['y'] + sb['height'] <= h, f'{w}: Season view is full width ({sb["width"]:.0f}px)')
        page.reload()
        page.wait_for_selector('#seasonBody .tables')
        page.wait_for_load_state('networkidle')
        check(page.evaluate(VISIBLE)['seasonPanel'] and not page.evaluate(VISIBLE)['weekSel']
              and page.get_attribute(SEASON_BTN, 'aria-pressed') == 'true', f'{w}: reload keeps the Season view')
        page.click(WEEK_BTN)
        check(page.evaluate(VISIBLE)['weekPanel'] and page.url.endswith(f'?view=week&week={cur}'), f'{w}: back to Week')
        page.goto(BASE + '/nfl/review.html?view=bogus&week=3')
        page.wait_for_selector('.tile')
        page.wait_for_load_state('networkidle')
        check(page.evaluate(VISIBLE)['weekPanel'] and page.url.endswith('?view=week&week=3') and page.input_value('#weekSel') == '3',
              f'{w}: invalid ?view= falls back to week, ?week= kept')
        page.goto(BASE + '/nfl/review.html?view=season&week=3')
        page.wait_for_selector('#seasonBody .tables')
        page.wait_for_load_state('networkidle')
        page.click(WEEK_BTN)
        check(page.input_value('#weekSel') == '3' and page.locator('.tile').count() == 16, f'{w}: ?week= survives the Season view')
        page.goto(BASE + f'/nfl/review.html?view=season&week={cur}')
        page.wait_for_selector('#seasonBody .tables')
        page.wait_for_load_state('networkidle')

        # Season tabs
        check(page.locator('#seasonBody .tables .card').count() == 4 and page.locator('#seasonBody table tr').count() == 20,
              f'{w}: 4 AFC division tables')
        buf = next(r for r in season['standings'] if r['team'] == 'BUF')
        row = page.locator('#seasonBody tr', has_text='Bills').inner_text().split()
        check(f'{buf["wins"]}-{buf["losses"]}' in row and str(buf['points_for']) in row and buf['streak'] in row, f'{w}: Bills row {row}')
        shot('standings')
        page.click('[data-conf-btn="NFC"]')
        check(page.locator('#seasonBody h4').all_inner_texts() == ['NFC EAST', 'NFC NORTH', 'NFC SOUTH', 'NFC WEST'], f'{w}: NFC toggle')
        page.click('[data-tab="playoffs"]')
        for c in ('AFC', 'NFC'):
            card = page.locator(f'#seasonBody [data-conf="{c}"]')
            logos = [x for x in card.locator('.seed-row img').evaluate_all('e => e.map(i => i.alt)')]
            pic = season['playoff_picture'][c]
            check(logos == pic['seeds'] + pic['hunt'], f'{w}: {c} seeds + hunt {logos}')
        note = page.inner_text('#seasonBody .note')
        check(('ESPN' in note) if all(p['seeded_by'] == 'espn' for p in season['playoff_picture'].values()) else ('Projected' in note), f'{w}: seed label "{note}"')
        shot('playoffs')
        page.click('[data-tab="odds"]')
        tabs = page.locator('#seasonHead [data-tab]').evaluate_all('e => e.map(b => b.dataset.tab)')
        check(tabs == ['standings', 'playoffs', 'odds', 'leaders', 'draft'], f'{w}: tab order {tabs}')
        check_odds(page, odds, f'{w} odds')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL)
              and page.evaluate('[...document.querySelectorAll(".odds-grid .card")].every(e => e.scrollWidth <= e.clientWidth + 1)'),
              f'{w}: odds tab, no page scroll / sideways overflow')
        shot('odds')
        page.evaluate("document.getElementById('seasonBody').scrollTop = 1e6")
        shot('odds_bottom')
        page.click('[data-tab="leaders"]')
        check(page.locator('#seasonBody .card').count() == 10, f'{w}: 10 leader categories')
        check(page.locator('#seasonBody .row').count() == sum(len(v) for v in season['leaders'].values()), f'{w}: top 10 rows each')
        sk = page.locator('#seasonBody [data-cat="sacks"] .val').first.inner_text()
        check(float(sk) == season['leaders']['sacks'][0]['value'], f'{w}: sacks leader {sk}')
        check(page.locator('#seasonBody a.plink').count() == sum(1 for v in season['leaders'].values() for r in v if r['player_id']), f'{w}: matched season leaders are links')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: leaders tab, no page scroll / overflow')
        shot('leaders')
        page.click('[data-tab="draft"]')
        r1 = [p for p in draft if p['round'] == 1]
        check(page.locator('.pick').count() == len(r1), f'{w}: {len(r1)} first-round picks')
        traded = sum(1 for p in r1 if p['original_team'] != p['team'])
        check(page.locator('.pick .from').count() == traded, f'{w}: {traded} "from" labels')
        check('Board as of' in page.inner_text('#seasonBody .note'), f'{w}: board-as-of caption')
        check(page.locator('a.draft-link').get_attribute('href') == 'nfl-formation-view.html?panel=draft', f'{w}: Draft panel link')
        shot('draft')

        # outside links
        links = page.locator('.links a')
        hrefs = links.evaluate_all('e => e.map(a => [a.textContent, a.href, a.target, a.rel])')
        check(len(hrefs) == 6 and all(x[1].startswith('https://') and x[2] == '_blank' and 'noopener' in x[3] for x in hrefs),
              f'{w}: 6 outside links {[x[0] for x in hrefs]}')
        check('fantasy' not in page.inner_text('body').lower() and 'fantasy' not in page.content().lower(), f'{w}: no fantasy content')
        lb = links.last.bounding_box()
        check(lb['y'] + lb['height'] <= h, f'{w}: links row on screen')

        # game panel
        page.click(WEEK_BTN)
        finals = page.locator('button.tile')
        gid = finals.first.get_attribute('data-game')
        game = next(g for g in week['games'] if g['id'] == gid)
        finals.first.click()
        page.wait_for_function(GD_OPEN)
        dbox = page.locator('#gameDetail').bounding_box()
        check(abs(dbox['width'] - 0.85 * w) < 2 and round(dbox['x'] + dbox['width']) == w
              and round(dbox['y']) == 52 and round(dbox['y'] + dbox['height']) == h,
              f'{w}: panel {dbox["width"]:.0f}px ({dbox["width"] / w:.0%}), full height under the header')
        check(f'game={gid}' in page.url and f'week={cur}' in page.url and 'view=week' in page.url, f'{w}: URL {page.url.split("?")[1]}')
        order = page.locator('#gameDetail .sec').evaluate_all('e => e.map(s => s.querySelector(".line") ? "score" : s.querySelector("h3").textContent)')
        check(order == ['score', 'Team stats', 'Player box score', 'Scoring summary', 'Highlights'], f'{w}: section order {order}')
        line = page.locator('#gameDetail .line tr').evaluate_all(
            'e => e.slice(1).map(r => [r.querySelector(".rec").textContent, ...[...r.querySelectorAll("td")].slice(1).map(d => d.textContent)])')
        check(line == [[game[t]['record'], *map(str, game[t]['linescore']), str(game[t]['score'])] for t in ('away', 'home')],
              f'{w}: linescore and records {line}')
        check(page.locator('#gameDetail .statrow').count() == 6 and page.locator('#gameDetail .play').count() == len(game['scoring_plays']),
              f'{w}: team stats + scoring summary')
        check_box(page, game, load('nfl/data/players_master.json'), f'{w}')
        check(page.locator('.tile.sel').count() == 1 and page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: selected tile, no scroll / overflow with the panel')
        rail = page.locator('.tile').evaluate_all('e => e.map(t => { const r = t.getBoundingClientRect(); return [r.x, r.right] })')
        check(len({round(x) for x, _ in rail}) == 1 and max(r for _, r in rail) <= dbox['x'], f'{w}: scoreboard is one column left of the panel')
        check(not page.locator('.combo').is_visible() and not page.locator('.links').is_visible(), f'{w}: leaders and links hidden behind the panel')
        shot('game')
        page.locator('#boxSec').scroll_into_view_if_needed()
        page.evaluate("() => { const b = document.querySelector('.gd-body'); b.scrollTop += document.getElementById('boxSec').getBoundingClientRect().top - b.getBoundingClientRect().top }")
        shot('game_box')
        two = page.locator('.box .card').evaluate_all('e => e.slice(0, 2).map(c => { const r = c.getBoundingClientRect(); return [r.x, r.y] })')
        check(two[0][0] < two[1][0] and abs(two[0][1] - two[1][1]) < 1, f'{w}: two team columns')
        check(page.evaluate(NOSCROLL), f'{w}: scrolling inside the panel does not scroll the page')
        page.reload()
        page.wait_for_function(GD_OPEN)
        check(page.locator('.tile.sel').get_attribute('data-game') == gid and page.locator('#boxSec').count() == 1, f'{w}: ?game= reload reopens it')
        page.click('#gameDetail h3 >> nth=0')
        check(page.evaluate(GD_OPEN), f'{w}: click inside keeps it open')
        page.locator('button.tile').nth(1).click()
        gid2 = page.locator('button.tile').nth(1).get_attribute('data-game')
        check(page.evaluate(GD_OPEN) and f'game={gid2}' in page.url, f'{w}: another tile switches games')
        page.click('#gameDetail .gd-back')
        check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: Back closes and drops ?game=')
        check(page.locator('.combo').is_visible(), f'{w}: Week view restored')
        page.locator('button.tile').first.click()
        page.click('#gameDetail .gd-close')
        check(not page.evaluate(GD_OPEN), f'{w}: x closes')
        page.locator('button.tile').first.click()
        page.keyboard.press('Escape')
        check(not page.evaluate(GD_OPEN), f'{w}: Esc closes')
        page.locator('button.tile').first.click()
        page.mouse.click(5, h - 5)
        check(not page.evaluate(GD_OPEN), f'{w}: click outside (empty space left of the panel) closes')
        page.locator('button.tile').first.click()
        page.click('.logo + .header-divider', force=True)
        check(not page.evaluate(GD_OPEN), f'{w}: click outside (header) closes')
        page.locator('button.tile').first.click()
        page.click('#fvCreditsBtn')
        page.keyboard.press('Escape')
        check(page.evaluate(GD_OPEN) and page.locator('#fvCredits').count() == 0, f'{w}: Esc on credits popup leaves the panel')
        page.locator('button.tile').first.click()
        check(not page.evaluate(GD_OPEN), f'{w}: same tile toggles closed')
        page.locator('button.tile').first.click()
        page.click(SEASON_BTN)
        check(not page.evaluate(GD_OPEN) and page.url.endswith(f'?view=season&week={cur}'), f'{w}: switching view closes the panel')
        page.goto(BASE + f'/nfl/review.html?view=season&week={cur}&game={gid}')
        page.wait_for_function(GD_OPEN)
        check(page.evaluate(VISIBLE)['weekPanel'] and 'view=week' in page.url, f'{w}: ?game= opens in the Week view')
        page.click('#gameDetail .gd-back')

        # week switch (also: a 16-game week, the last tile stays visible in the one-column scoreboard)
        page.locator('button.tile').first.click()
        page.select_option('#weekSel', '3')
        page.wait_for_function('document.querySelectorAll(".tile").length === 16')
        check('Week 3' in page.inner_text('#caption') and not page.evaluate(GD_OPEN) and page.url.endswith('?view=week&week=3'), f'{w}: week switch to 3')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: 16-game week, no page scroll')
        page.screenshot(path=os.path.join(SHOTS, f'review_week3_{w}.png'))
        lg = page.locator('button.tile').last.get_attribute('data-game')
        page.goto(BASE + f'/nfl/review.html?week=3&game={lg}')
        page.wait_for_function(GD_OPEN)
        t, p = page.locator('.tile.sel').bounding_box(), page.locator('#weekPanel').bounding_box()
        check(t['y'] >= p['y'] and t['y'] + t['height'] <= p['y'] + p['height'] and page.evaluate(NOSCROLL), f'{w}: last game: its tile is scrolled into view')

        # leader links -> FormationView sidebar (weekly passing leader, then a season leader)
        for where in ('weekly', 'season'):
            page.goto(BASE + '/nfl/review.html')
            page.wait_for_selector('.combo a.plink')
            if where == 'weekly':
                link = page.locator('.combo [data-cat="pass"] a.plink').first
            else:
                page.click(SEASON_BTN)
                page.click('[data-tab="leaders"]')
                link = page.locator('#seasonBody [data-cat="rushingYards"] a.plink').first
            name, href = link.inner_text(), link.get_attribute('href')
            with page.expect_navigation():
                link.click()
            page.wait_for_selector('#playersLayer .player-node')
            page.wait_for_timeout(1200)
            s = page.evaluate(SIDEBAR)
            check(s['open'] and name.split()[-1].lower() in s['text'].lower(), f'{w}: {where} leader {name} -> FormationView sidebar ({href})')
        page.screenshot(path=os.path.join(SHOTS, f'review_link_{w}.png'))

        # draft pick -> that team's Draft panel
        page.goto(BASE + '/nfl/review.html?view=season')
        page.wait_for_selector('#seasonBody .tables')
        page.click('[data-tab="draft"]')
        pick = page.locator('.pick').first
        team = re.search(r'team=(\w+)', pick.get_attribute('href')).group(1)
        with page.expect_navigation():
            pick.click()
        page.wait_for_function("document.getElementById('playerSidebar') && document.querySelector('#playerSidebar.open') "
                               "&& !document.getElementById('playerSidebar').innerText.includes('Loading')")
        page.wait_for_timeout(1500)  # panel slide-in
        s = page.evaluate(SIDEBAR)
        ok = s['open'] and 'mock draft' in s['text'].lower() and f'R1 #{r1[0]["pick"]}' in s['text'] and f'team={team}' in page.url
        if not ok:
            print('     debug', page.url, s['open'], repr(s['text'][:200]))
        check(ok, f'{w}: draft pick -> {team} Draft panel')
        page.screenshot(path=os.path.join(SHOTS, f'review_draftpanel_{w}.png'))
        check(not errs, f'{w}: no page errors {errs}')
        page.close()

    # Total TD parsing: known formats, then every stored week
    page = b.new_page(viewport={'width': 1280, 'height': 900})
    page.goto(BASE + '/nfl/review.html')
    page.wait_for_selector('.tile')
    cases = [
        ('Eli Raridon 2 Yd pass from Drake Maye (Andy Borregales Kick)', 'Eli Raridon'),
        ('Kyren Williams 5 Yd Rush (Harrison Mevis Kick)', 'Kyren Williams'),
        ('Josh Allen 1 Yd Run (Josh Allen Pass to Dalton Kincaid for Two-Point Conversion)', 'Josh Allen'),
        ('T.J. Watt 35 Yd Interception Return (Chris Boswell Kick)', 'T.J. Watt'),
        ('Devontez Walker 86 Yd Kickoff Return (Riley Patterson Kick)', 'Devontez Walker'),
        ('Myles Price 86 Yd Punt Return (Will Reichard Kick)', 'Myles Price'),
        ('James Mitchell 0 Yd Fumble Recovery (Brandon Aubrey Kick)', 'James Mitchell'),
        ('Gracen Halton Fumble Recovery in End Zone (Eddy Pineiro Kick)', 'Gracen Halton'),
        ('Oluwafemi Oladejo 14 Yd return of blocked punt (J.Slye kick)', 'Oluwafemi Oladejo'),
        ('Brock Purdy complete pass to Mike Evans for 2 yards, lateral to Deebo Samuel for 80 yards (Eddy Pineiro Kick)', 'Deebo Samuel'),
        ('(No Huddle) J.Gibbs up the middle for 1 yard, TOUCHDOWN. J.Bates extra point is GOOD, Center-H.Hatten, Holder-J.Fox.', 'J.Gibbs'),
        ('(Shotgun) J.Allen pass short right to K.Shakir for 5 yards, TOUCHDOWN.', 'K.Shakir'),
        ('Something nobody has seen', None),
    ]
    for text, want in cases:
        got = page.evaluate('t => tdScorer(t)', text)
        check(got == want, f'tdScorer -> {got!r} for "{text[:60]}"')
    total, bad = 0, []
    for n in idx['weeks']:
        wk = load(f'nfl/data/review/week_{idx["season"]}_{n}.json')
        res = page.evaluate("""wk => wk.games.map(g => touchdownPlays(g).map(p => {
            const raw = tdScorer(p.text); return { team: p.team, text: p.text,
              name: raw && resolveScorer(raw, p.team, wk.games.flatMap(x => x.leaders)).name }; }))""", wk)
        for g, plays in zip(wk['games'], res):
            total += len(plays)
            if [p['text'] for p in plays] != [p['text'] for p in td_plays(g)]:
                bad.append((n, 'plays differ', g['id']))
            bad += [(n, 'unparsed', p['text']) for p in plays if not p['name']]
            for l in g['leaders']:
                if l['cat'] not in ('rush', 'rec'):
                    continue
                m = re.search(r'(\d+) TD', l['line'])
                # this leader's rushing / receiving TDs, ignoring the extra-point note in parentheses
                k = 0
                for p in plays:
                    if p['team'] != l['team'] or p['name'] != l['name']:
                        continue
                    body = re.sub(r'^\([^)]*\)\s*', '', p['text']).split(' (')[0]
                    if l['cat'] == 'rec':
                        k += ' pass' in body
                    else:
                        k += re.search(r'Yd (Rush|Run)|up the middle', body) is not None
                if k != (int(m.group(1)) if m else 0):
                    bad.append((n, l['cat'], l['name'], l['line'], k))
    check(not bad, f'{total} touchdown plays in {len(idx["weeks"])} weeks parse and match the leader lines {bad[:6]}')
    page.close()

    # a leader who is not a default starter: "not in the lineup" sidebar
    master = load('nfl/data/players_master.json')
    state = """() => { const s = document.getElementById('playerSidebar'); return {
        open: s.classList.contains('open'), text: s.textContent, name: (s.querySelector('.sb-name') || {}).textContent || '',
        note: (s.querySelector('.sb-bench-note') || {}).textContent || '', subs: s.querySelectorAll('.sb-sub, .sort-toggle, .sb-cmp-actions').length,
        adv: s.querySelectorAll('.sb-stat').length, grid: s.querySelectorAll('.sb-cell').length,
        selected: document.querySelectorAll('.player-node.selected').length, url: location.search } }"""
    fv = BASE + '/nfl/nfl-formation-view.html'
    for (w, h) in [(1280, 900), (1920, 1080)]:
        page = b.new_page(viewport={'width': w, 'height': h})
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))

        def visit(query):
            page.goto(fv + query)
            page.wait_for_selector('#playersLayer .player-node')
            page.wait_for_timeout(700)
            return page.evaluate(state)

        def closed():
            st = page.evaluate(state)
            return not st['open'] and 'player=' not in st['url']

        bench = None
        for l in (x for g in week['games'] for x in g['leaders']):
            p = master.get(l['player_id'] or '')
            if not p or p['depth'] == 1 or p['standard_pos'] not in ('RB', 'WR') or not p.get('stats'):
                continue
            s = visit(f'?team={p["team"]}&player={l["player_id"]}')
            if s['note']:
                bench = (l['player_id'], p, l['name'])
                break
        check(bench is not None, f'{w}: found a Week {cur} leader who is not on the field')
        pid, p, name = bench
        query = f'?team={p["team"]}&player={pid}'
        check(s['open'] and name.split()[-1].lower() in s['name'].lower() and s['note'] == f'Not in the current lineup (depth {p["depth"]})',
              f'{w}: {name} ({p["team"]}): "{s["note"]}"')
        check(s['subs'] == 0 and 'Substitutes' not in s['text'] and 'Swap' not in s['text'], f'{w}: no substitutes or Swap')
        check(s['grid'] > 0 and (s['adv'] > 0) == ('Advanced Stats' in s['text']), f'{w}: season stats {s["grid"]} cells, advanced rows {s["adv"]}')
        check(f'player={pid}' in s['url'] and s['selected'] == 0, f'{w}: ?player= kept, no card selected')
        page.screenshot(path=os.path.join(SHOTS, f'review_bench_{w}.png'))
        page.click('#playerSidebar .sb-close')
        check(closed(), f'{w}: x closes and clears ?player=')
        visit(query)
        page.keyboard.press('Escape')
        check(closed(), f'{w}: Esc closes and clears ?player=')
        visit(query)
        page.locator('.field-canvas').click(position={'x': 8, 'y': 8})
        check(closed(), f'{w}: empty-field click closes and clears ?player=')
        visit(query)
        page.locator('#defPersonnelGroup .ctrl-btn').nth(0).click()
        s = page.evaluate(state)
        check(s['note'] != '' and f'player={pid}' in s['url'], f'{w}: personnel change keeps the card')
        page.locator('#playersLayer .player-node[data-pos="QB"] .p-card').click()
        s = page.evaluate(state)
        check(s['note'] == '' and s['subs'] > 0 and 'Substitutes' in s['text'] and s['selected'] == 1 and f'player={pid}' not in s['url'],
              f'{w}: clicking a starter shows the normal sidebar with substitutes')
        starter = re.search(r'player=([\w-]+)', s['url']).group(1)
        s = visit(f'?team={p["team"]}&player={starter}')
        check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1, f'{w}: on-field ?player= unchanged')
        visit(query)
        page.evaluate("selectTeam(currentTeam === 'BUF' ? 'NE' : 'BUF')")
        page.wait_for_timeout(500)
        check(closed(), f'{w}: team switch drops it')
        other = 'NE' if p['team'] != 'NE' else 'BUF'
        check(not visit(f'?team={other}&player={pid}')['open'], f"{w}: another team's player ignored")
        check(not visit(f'?team={p["team"]}&player=nope')['open'], f'{w}: unknown id ignored')
        page.evaluate("localStorage.setItem('fieldview_nfl_sidebar', 'off')")
        visit(query)
        check(not page.evaluate(state)['open'], f'{w}: sidebar toggle Off: ignored')
        page.evaluate("localStorage.removeItem('fieldview_nfl_sidebar')")
        # a bench player that a personnel change puts on the field (backup tight end in 12 personnel)
        tes = [(i, x) for i, x in master.items() if x['standard_slot'] == 'TE' and x['depth'] == 2 and not x['injured'] and x.get('madden')]
        moved = None
        for i, x in sorted(tes, key=lambda t: t[1]['team']):
            if not visit(f'?team={x["team"]}&player={i}')['note']:
                continue
            page.locator('#offPersonnelGroup .ctrl-btn').nth(1).click()
            s = page.evaluate(state)
            if not s['note']:
                moved = (x['canonical_name'], s)
                break
        check(bool(moved) and moved[1]['subs'] > 0 and moved[1]['selected'] == 1,
              f'{w}: {moved and moved[0]} moves to the normal sidebar in 12 personnel')
        check(not errs, f'{w}: FormationView no page errors {errs}')
        page.close()

    # a panel narrower than two columns, and full width under 800px
    gid = week['games'][0]['id']
    for (w, h) in [(1000, 800), (700, 900)]:
        page = b.new_page(viewport={'width': w, 'height': h})
        page.goto(BASE + f'/nfl/review.html?week={cur}&game={gid}')
        page.wait_for_function(GD_OPEN)
        page.wait_for_load_state('networkidle')
        dbox = page.locator('#gameDetail').bounding_box()
        want = w if w <= 800 else min(0.85 * w, w - 160)
        check(abs(dbox['width'] - want) < 2, f'{w}: panel {dbox["width"]:.0f}px')
        hb = page.locator('header.header').bounding_box()
        check(abs(dbox['y'] - hb['y'] - hb['height']) < 1 and abs(dbox['y'] + dbox['height'] - h) < 1, f'{w}: panel fills the height under the header')
        if w < 768:  # the shared small-screen notice adds its own height above the header until dismissed
            page.evaluate("() => localStorage.setItem('fieldview_smallscreen_dismissed', '1')")
            page.reload()
            page.wait_for_function(GD_OPEN)
            page.wait_for_load_state('networkidle')
            check(page.locator('#fvBanner').count() == 0 and round(page.locator('#gameDetail').bounding_box()['y']) == 52, f'{w}: notice dismissed')
        two = page.locator('.box .card').evaluate_all('e => e.slice(0, 2).map(c => c.getBoundingClientRect().x)')
        check(two[0] == two[1], f'{w}: box tables stacked')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: no page scroll / sideways overflow')
        page.screenshot(path=os.path.join(SHOTS, f'review_game_{w}.png'))
        page.click('#gameDetail .gd-back')
        check(not page.evaluate(GD_OPEN), f'{w}: Back closes')
        page.close()

    # every stored game: a box score, two teams, one stat per label
    games, bad = 0, []
    for n in idx['weeks']:
        for g in load(f'nfl/data/review/week_{idx["season"]}_{n}.json')['games']:
            games += 1
            if {c['team'] for c in g.get('box', [])} != {g['home']['team'], g['away']['team']}:
                bad.append((n, g['id'], 'box teams'))
            bad += [(n, g['id'], a['name']) for c in g.get('box', []) for a in c['athletes'] if len(a['stats']) != len(c['labels'])]
    check(not bad, f'{games} stored games have a box score for both teams {bad[:5]}')

    # Simulate a partial regular-season week even after the real season moves into the playoffs.
    nxt = 3
    full = load(f'nfl/data/review/week_{idx["season"]}_{nxt}.json')
    part = {'season': idx['season'], 'week': nxt, 'partial': True, 'games_remaining': 10, 'games': full['games'][:3],
            'pending': [{'id': 'p' + g['id'], 'date': g['date'], 'state': 'pre',
                         'home': {'team': g['home']['team']}, 'away': {'team': g['away']['team']}} for g in full['games'][3:13]]}
    fake_idx = {**idx, 'weeks': [1, 2, nxt], 'latest_week': 2, 'current_week': nxt, 'partial_weeks': {str(nxt): 10}}
    for (w, h) in [(1280, 900), (1920, 1080)]:
        page = b.new_page(viewport={'width': w, 'height': h})
        page.route('**/data/review/index.json', lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(fake_idx)))
        page.route(f'**/data/review/week_{idx["season"]}_{nxt}.json', lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(part)))
        page.goto(BASE + '/nfl/review.html')
        page.wait_for_selector('.tile')
        label = page.locator('#weekSel option:checked').inner_text()
        check(label == f'Week {nxt} (in progress: 10 games left)', f'partial {w}: selector "{label}"')
        check(page.inner_text('#caption').startswith(f'Week {nxt} so far, as of'), f'partial {w}: caption')
        check(page.locator('button.tile').count() == 3 and page.locator('.tile.pending').count() == 10, f'partial {w}: 3 final + 10 pending tiles')
        page.locator('.tile.pending').first.click()
        check(not page.evaluate(GD_OPEN), f'partial {w}: pending game has no panel')
        check(page.evaluate(NOSCROLL), f'partial {w}: no page scroll')
        page.screenshot(path=os.path.join(SHOTS, f'review_partial_SIMULATED_{w}.png'))
        page.close()

    # Route postseason slates in memory. Use real game details and player links from the regular season.
    counts = {19: 6, 20: 4, 21: 2, 22: 1}
    slates = {}
    for n, count in counts.items():
        games = json.loads(json.dumps(full['games'][:count]))
        for game in games:
            for side in ('home', 'away'):
                del game[side]['record']
        slates[n] = {'season': idx['season'], 'week': n, 'games': games}
    part = {**slates[19], 'games': slates[19]['games'][:2], 'partial': True, 'games_remaining': 4,
            'pending': [{k: g[k] for k in ('id', 'date', 'home', 'away')} | {'state': 'pre'}
                        for g in slates[19]['games'][2:]]}

    def response(body):
        return lambda route: route.fulfill(json=body)

    for w, h in ((1280, 900), (1920, 1080)):
        page = b.new_page(viewport={'width': w, 'height': h})
        page.route('**/data/review/index.json',
                   response({**idx, 'weeks': [3, 19], 'latest_week': 3, 'current_week': 19, 'partial_weeks': {'19': 4}}))
        round_file = f'**/data/review/week_{idx["season"]}_19.json'
        page.route(round_file, response(part))
        page.goto(BASE + '/nfl/review.html?week=20')
        wait_for_week(page, 19)
        check(page.locator('#weekSel option').all_text_contents() == ['Wild Card (in progress: 4 games left)', 'Week 3'],
              f'postseason {w}: partial Wild Card selected and future rounds absent')
        heading = page.locator('#weekPanel .panel-title')
        check(page.url.endswith('?view=week&week=19') and heading.text_content().startswith('Wild Card')
              and page.locator('button.tile').count() == 2
              and page.locator('.tile.pending').count() == 4, f'postseason {w}: two final and four pending games')
        page.locator('.tile.pending').first.click()
        check(not page.evaluate(GD_OPEN) and page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL),
              f'postseason {w}: pending game stays closed, no page overflow')

        page.unroute('**/data/review/index.json')
        page.unroute(round_file)
        page.route('**/data/review/index.json',
                   response({**idx, 'weeks': [3, *counts], 'latest_week': 22, 'current_week': 22, 'partial_weeks': {}}))
        for n, slate in slates.items():
            page.route(f'**/data/review/week_{idx["season"]}_{n}.json', response(slate))
        page.goto(BASE + '/nfl/review.html')
        wait_for_week(page, 22)
        check(page.url.endswith('?view=week&week=22')
              and page.locator('#weekSel option').all_text_contents() == [*reversed(ROUND_NAMES.values()), 'Week 3'],
              f'postseason {w}: complete Super Bowl opens by default')
        for n, count in counts.items():
            label = ROUND_NAMES[n]
            page.select_option('#weekSel', str(n))
            wait_for_week(page, n)
            check(heading.text_content().startswith(label)
                  and page.locator('#caption').inner_text() == f'{label}, as of {idx["last_changed"]}'
                  and page.locator('button.tile').count() == count
                  and page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'postseason {w}: {label} layout and games')
            page.locator('button.tile').first.click()
            check(page.evaluate(GD_OPEN) and page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL)
                  and page.locator('#gameDetail .line .rec').count() == 0, f'postseason {w}: {label} game detail')
            page.click('#gameDetail .gd-back')
        game = slates[22]['games'][0]
        page.goto(BASE + f'/nfl/review.html?week=22&game={game["id"]}')
        page.wait_for_function(GD_OPEN)
        check(page.locator('.tile.sel').get_attribute('data-game') == game['id']
              and page.locator('#gameDetail .play').count() == len(game['scoring_plays'])
              and page.locator('#boxSec a.plink').count() > 0, f'postseason {w}: deep link, scoring and linked box score')
        page.keyboard.press('Escape')
        page.select_option('#weekSel', '3')
        wait_for_week(page, 3)
        check(heading.text_content().startswith('This week'), f'postseason {w}: regular week navigation')
        page.close()

    page = b.new_page(viewport={'width': 1280, 'height': 900})
    page.goto(BASE + '/nfl/review.html?week=10')
    page.wait_for_selector('.tile')
    page.locator('button.tile:has(.hl-flag)').first.click()
    page.wait_for_selector('#gameDetail .hl')
    a = page.locator('#gameDetail .hl').first
    check(a.get_attribute('target') == '_blank' and 'noopener' in a.get_attribute('rel'), 'highlight opens ESPN in a new tab with noopener')
    a.scroll_into_view_if_needed()
    page.screenshot(path=os.path.join(SHOTS, 'review_highlight.png'))
    page.goto(BASE + '/nfl/review.html?week=10&game=nope')
    page.wait_for_selector('.tile')
    check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, 'unknown ?game= ignored')
    w10 = load(f'nfl/data/review/week_{idx["season"]}_10.json')
    w10['games'][0]['box'] = []
    del w10['games'][1]['box']
    page.route('**/data/review/week_*_10.json', lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(w10)))
    for i, what in ((0, 'empty'), (1, 'missing')):
        page.goto(BASE + f'/nfl/review.html?week=10&game={w10["games"][i]["id"]}')
        page.wait_for_function(GD_OPEN)
        check(page.locator('#boxSec').count() == 0 and page.locator('#gameDetail .sec').count() == 4, f'{what} box: no box score section')
    page.close()

    # poisoned data everywhere
    page = b.new_page(viewport={'width': 1280, 'height': 900})
    poison = '<img src=x onerror=window.__pwn=1>'
    bad = {'season': idx['season'], 'week': 10, 'games': [{
        'id': 'x1"' + poison, 'date': '2026-11-13T01:15Z', 'status': 'Final' + poison, 'venue': poison,
        'home': {'team': 'NYG<b>', 'name': poison, 'score': poison, 'winner': True, 'record': '1-0<i>'},
        'away': {'team': 'WAS', 'score': 0, 'winner': False, 'record': '0-1'},
        'team_stats': {'home': {'totalYards': poison}, 'away': {}},
        'leaders': [{'cat': 'pass', 'team': 'NYG<b>', 'name': poison, 'line': '1 YDS ' + poison, 'player_id': '__proto__', 'pos': poison}],
        'scoring_plays': [{'quarter': poison, 'clock': poison, 'team': 'WAS', 'text': poison, 'away': poison, 'home': 0}],
        'highlights': [{'title': poison, 'thumbnail': 'javascript:alert(1)', 'url': 'javascript:alert(1)'}],
        'box': [{'team': t, 'category': c, 'labels': [poison, 'YDS'], 'athletes': [
                    {'name': poison, 'espn_id': poison, 'gsis_id': poison, 'player_id': pid, 'pos': poison, 'stats': [poison, poison]}
                    for pid in (None, '__proto__', poison)]}
                for t in ('NYG<b>', 'WAS') for c in ('passing', 'defensive', poison)]}]}
    bad['games'][0]['away'].update(name=poison, linescore=[poison])
    bad_season = json.loads(json.dumps(season))
    bad_season['standings_updated'] = bad_season['leaders_updated'] = poison
    for r in bad_season['standings']:
        r.update(name=poison, streak=poison, wins=poison, points_for=poison, division='AFC East' + poison if r['conference'] == 'AFC' else r['division'])
    for rows in bad_season['leaders'].values():
        rows[0].update(name=poison, pos=poison, rank=poison, team=poison)
    bad_draft = [{**p, 'team': poison if p['pick'] == 1 else p['team'], 'original_team': poison} for p in draft]
    serve = lambda body: (lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(body)))
    page.route('**/data/review/week_*_10.json', serve(bad))
    page.route('**/data/review/season_*.json', serve(bad_season))
    page.route('**/data/draft_order.json', serve(bad_draft))
    page.route('**/data/draft_meta.json', serve({'board_last_changed': poison, 'sources': {'draft_order_source': 'otc'}}))
    page.route('**/data/review/index.json', serve({**idx, 'last_changed': poison}))
    page.goto(BASE + '/nfl/review.html?week=10')
    page.wait_for_selector('.tile')
    page.locator('button.tile').first.click()
    page.wait_for_function(GD_OPEN)
    clean = 'window.__pwn === undefined && !document.querySelector("img[src=x]")'
    page.wait_for_timeout(300)
    check(page.evaluate(clean), 'poisoned week data renders as text')
    check(page.locator('.box .card').count() == 4 and page.locator('.box tr').count() == 16
          and poison in page.locator('.box .nm').first.inner_text() and poison in page.locator('.box th').nth(1).inner_text()
          and page.locator('.box td:not(.who)').first.inner_text() == poison, 'poisoned box score strings escaped (unknown category ignored)')
    check(page.locator('.hl').count() == 0, 'non-https highlight URL dropped')
    page.keyboard.press('Escape')
    page.click(SEASON_BTN)
    for tab in ('standings', 'playoffs', 'leaders', 'draft'):
        page.click(f'[data-tab="{tab}"]')
        page.wait_for_timeout(200)
        check(page.evaluate(clean), f'poisoned {tab} tab renders as text')
    page.close()

    # odds: missing file, season over, poisoned strings
    serve_odds = lambda body: (lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(body)))
    over = json.loads(json.dumps(odds))
    over.update(games_left=0, games=[])
    for t in over['teams']:
        t['next'] = None
        for k in ('playoffs', 'division', 'bye', 'conf', 'sb', 'pick_first', 'pick_top5'):
            t[k] = round(t[k])
    evil = '<img src=x onerror=window.__pwn=1>'
    hostile = json.loads(json.dumps(odds))
    hostile.update(sims=evil, fetched_at=evil)
    for t in hostile['teams']:
        t['team'], t['record'] = evil + t['team'], [evil, evil, 0]
        t['next'] = {'opp': evil, 'home': False, 'playoffs_if_win': 0.9, 'playoffs_if_loss': 0.1}
        t['division'] = evil
    edge = json.loads(json.dumps(odds))
    edge['teams'][0].update(playoffs=0.995, division=0.0049, bye=1, conf=0, sb=0.994)
    for name, route in (('missing', lambda r: r.fulfill(status=404, body='')), ('over', serve_odds(over)),
                        ('poisoned', serve_odds(hostile)), ('edge', serve_odds(edge))):
        page = b.new_page(viewport={'width': 1280, 'height': 900})
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.route('**/data/review/odds_*.json', route)
        page.goto(BASE + '/nfl/review.html?view=season')
        page.wait_for_selector('#seasonBody .tables')
        page.wait_for_load_state('networkidle')
        page.click('[data-tab="odds"]')
        if name == 'missing':
            check(page.inner_text('#seasonBody').strip() == 'No odds yet', 'missing odds file: "No odds yet"')
            page.click('[data-tab="standings"]')
            check(page.locator('#seasonBody .tables .card').count() == 4, 'missing odds file: other tabs work')
        elif name == 'over':
            check_odds(page, over, 'games_left 0')
            check(page.locator('#bigGames').count() == 0, 'games_left 0: no Biggest games')
        elif name == 'edge':
            check_odds(page, edge, 'rounding edges')
        else:
            page.wait_for_timeout(300)
            check(page.evaluate('window.__pwn === undefined && !document.querySelector("img[src=x]")')
                  and evil in page.inner_text('#seasonBody'), 'poisoned odds strings render as text')
        check(not errs and page.evaluate(NOSCROLL), f'odds {name}: no page errors, no scroll {errs}')
        page.close()

    # season file missing: week still works
    page = b.new_page(viewport={'width': 1280, 'height': 900})
    errs = []
    page.on('pageerror', lambda e: errs.append(str(e)))
    page.route('**/data/review/season_*.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/nfl/review.html')
    page.wait_for_selector('.tile')
    page.click(SEASON_BTN)
    check('No data' in page.inner_text('#seasonBody') and not errs, 'missing season file: message, week still renders')
    page.click('[data-tab="draft"]')
    check(page.locator('.pick').count() == 32, 'draft order independent of the season file')
    check(page.locator('header.header').get_by_text('Credits').count() >= 1, 'Credits & disclaimer link in header')
    b.close()
print('\nFAILS:', fails if fails else 'none')
sys.exit(1 if fails else 0)
