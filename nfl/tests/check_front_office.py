"""Playwright check for nfl/front-office.html (Playoff Picker) and its hand-off to the FormationView mock draft.
Run from the repo root with `python -m http.server 8765` up. Real data, 1280x900 and 1920x1080.
Screenshots go to nfl/tests/screens/front_office_* (gitignored).
Usage: fieldview_env\\Scripts\\python.exe nfl/tests/check_front_office.py [base_url]
"""
import copy, json, os, sys
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8765').rstrip('/')
PAGE = f'{BASE}/nfl/front-office.html'
SHOTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'screens')
os.makedirs(SHOTS, exist_ok=True)
fails, errors = [], []


def check(c, m):
    print(('PASS ' if c else 'FAIL ') + m)
    if not c:
        fails.append(m)


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


index = load('nfl/data/review/index.json')
sched = load(f'nfl/data/review/schedule_{index["season"]}.json')
official = load('nfl/data/draft_order.json')
open_games = [g for g in sched['games'] if g['type'] == 'REG' and 'home_score' not in g]
key_of = lambda g: f"{g['week']}:{g['away']}@{g['home']}"
XSS = '<img src=x onerror="window.__xss=1">'

NOSCROLL = ('document.documentElement.scrollHeight <= innerHeight && document.body.scrollHeight <= innerHeight'
            ' && document.documentElement.scrollWidth <= innerWidth')
NOHSCROLL = '[...document.querySelectorAll("#picksBody, #tabBody, .card")].every(e => e.scrollWidth <= e.clientWidth + 1)'
STORED = '() => JSON.parse(localStorage.getItem("fieldview_nfl_picker"))'
ORDER_KEY = '() => localStorage.getItem("fieldview_nfl_order")'
MOCK = '() => JSON.parse(localStorage.getItem("fieldview_nfl_mock"))'
# stored playoff picks that match no matchup in the current bracket
STALE = """s => { const E = SeasonEngine, p = JSON.parse(localStorage.getItem('fieldview_nfl_picker')).picks;
  const live = new Set(); E.project(s, p).bracket.rounds.forEach((r, i) => r.forEach(g => { if (g.hi && g.lo) live.add(E.postKey(E.ROUNDS[i], g.hi, g.lo)); }));
  return Object.keys(p.post).filter(k => !live.has(k)); }"""


def tab(page, name):
    page.click(f'#tabs [data-tab="{name}"]')


def game(g):
    return f'#picksBody .game[data-key="{key_of(g)}"]'


def fresh(page, url=PAGE):
    page.goto(url)
    page.evaluate('localStorage.clear()')
    page.goto(url)
    page.wait_for_selector('#tabBody .card, #tabBody .msg, #tabBody .pick')


def play_bracket(page):
    for _ in range(20):
        b = page.locator('#tabBody .match:not(.real):not(:has(.side.sel)) button.side')
        if not b.count():
            break
        b.first.click()


def main():
    weeks = sorted({g['week'] for g in open_games})
    with sync_playwright() as p:
        br = p.chromium.launch()
        for w, h in ((1280, 900), (1920, 1080)):
            print(f'--- {w}x{h}')
            ctx = br.new_context(viewport={'width': w, 'height': h})
            page = ctx.new_page()
            page.on('pageerror', lambda e: errors.append(str(e)))
            fresh(page)
            check(page.locator('#picksBody button.g-team').count() == 2 * sum(g['week'] == weeks[0] for g in open_games),
                  'first week with games left is shown')
            check(page.locator('#weekSel option').count() == len(weeks), 'week selector lists only weeks with games left')
            check(page.locator('.view-toggle a').all_inner_texts() == ['FORMATION', 'REVIEW'], 'header links')
            check('?tool=picker&tab=seeds' in page.url and f'{len(open_games)} games left to pick' in page.inner_text('#seedNote'), 'URL and seeds note')
            check(page.locator('#tabBody .card[data-conf="AFC"] .seed-row').count() == 11, '7 seeds + next 4')

            # pick, clear, tie
            g = [x for x in open_games if x['week'] == weeks[0]][0]
            before = page.inner_text(f'{game(g)} button[data-pick="{g["home"]}"] .rec')
            page.click(f'{game(g)} button[data-pick="{g["home"]}"]')
            check(page.evaluate(STORED)['picks']['reg'] == {key_of(g): g['home']}, 'pick is stored')
            check(page.inner_text(f'{game(g)} button[data-pick="{g["home"]}"] .rec') != before, 'record includes the pick')
            page.click(f'{game(g)} button[data-pick="{g["home"]}"]')
            check(page.evaluate(STORED)['picks']['reg'] == {}, 'clicking the pick again clears it')
            page.click(f'{game(g)} button[data-pick="TIE"]')
            check(page.evaluate(STORED)['picks']['reg'] == {key_of(g): 'TIE'} and '-' in page.inner_text(f'{game(g)} button[data-pick="{g["home"]}"] .rec'), 'tie')

            # fill keeps picks; reload keeps picks
            for btn, label in (('#favBtn', 'favorites'), ('#simBtn', 'simulate')):
                page.click('#clearBtn'); page.click('#clearBtn')
                page.click(f'{game(g)} button[data-pick="TIE"]')
                page.click(btn)
                reg = page.evaluate(STORED)['picks']['reg']
                check(len(reg) == len(open_games) and reg[key_of(g)] == 'TIE', f'{label}: every game picked, existing pick kept')
                check(page.locator('#seedNote').count() == 0, f'{label}: no open-games note')
            stored = page.evaluate(STORED)
            page.reload(); page.wait_for_selector('#tabBody .card')
            check(page.evaluate(STORED) == stored and page.locator(f'{game(g)} .g-tie.sel').count() == 1, 'reload keeps picks')
            page.click('#clearBtn')
            check('Confirm' in page.inner_text('#clearBtn') or 'CONFIRM' in page.inner_text('#clearBtn'), 'clear asks to confirm')
            check(page.evaluate(STORED) == stored, 'one click clears nothing')
            page.wait_for_timeout(3300)
            check(page.inner_text('#clearBtn').upper() == 'CLEAR PICKS', 'confirm expires')
            page.click('#clearBtn'); page.click('#clearBtn')
            check(page.evaluate(STORED)['picks'] == {'reg': {}, 'post': {}}, 'clear picks')

            # bracket before the season is decided
            tab(page, 'bracket')
            check(page.locator('#tabBody button.side').count() == 0 and page.locator('#bracketNote').count() == 1
                  and page.locator('.round[data-round="WC"] .match').count() == 6, 'open season: matchups shown, not clickable')
            # through to a champion, by hand
            page.click('#favBtn')
            picks = page.evaluate(STORED)['picks']
            page.evaluate('v => localStorage.setItem("fieldview_nfl_picker", JSON.stringify(v))',
                          {'version': 1, 'season': sched['season'], 'picks': {'reg': picks['reg'], 'post': {}}})
            page.goto(f'{PAGE}?tool=picker&tab=bracket'); page.wait_for_selector('#tabBody button.side')
            check(page.locator('#tabBody button.side').count() == 12 and page.locator('#champion').count() == 0, '?tab=bracket, six wild card games open')
            first = page.locator('#tabBody button.side').first
            team, key = first.get_attribute('data-team'), first.get_attribute('data-key')
            first.click()
            check(page.evaluate(STORED)['picks']['post'] == {key: team}, 'playoff pick stored')
            page.click(f'#tabBody button.side[data-key="{key}"][data-team="{team}"]')
            check(page.evaluate(STORED)['picks']['post'] == {}, 'playoff pick cleared')
            play_bracket(page)
            post = page.evaluate(STORED)['picks']['post']
            check(len(post) == 13 and page.locator('#champion').count() == 1, f'bracket to a champion ({len(post)} picks)')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), 'bracket: no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'front_office_bracket_{w}.png'))

            # a changed regular-season pick drops impossible playoff picks
            flip = page.evaluate("""s => { const E = SeasonEngine, p = JSON.parse(localStorage.getItem('fieldview_nfl_picker')).picks;
              for (const g of s.games) { const k = E.gameKey(g); if (g.type !== 'REG' || E.played(g)) continue;
                const to = p.reg[k] === g.home ? g.away : g.home, n = E.prune(s, { reg: { ...p.reg, [k]: to }, post: p.post });
                if (Object.keys(n.post).length < Object.keys(p.post).length) return { week: g.week, key: k, to }; }
              return null; }""", sched)
            if flip:
                page.select_option('#weekSel', str(flip['week']))
                page.click(f'#picksBody .game[data-key="{flip["key"]}"] button[data-pick="{flip["to"]}"]')
                left = page.evaluate(STORED)['picks']['post']
                check(len(left) < 13 and page.evaluate(STALE, sched) == [], f'changed pick drops impossible playoff picks (13 -> {len(left)})')
            else:
                check(False, 'found a pick that changes the bracket')
            page.click('#picksBody button.g-team.sel >> nth=0')   # one game open again
            check(page.locator('#tabBody button.side').count() == 0 and page.evaluate(STALE, sched) == [], 'reopened season: bracket locked, no stale picks')

            # seeds / draft / odds against the engine
            page.click('#favBtn')
            tab(page, 'draft')
            want = page.evaluate("""([s, rows]) => { const E = SeasonEngine, p = JSON.parse(localStorage.getItem('fieldview_nfl_picker')).picks;
              return E.applyDraftOrder(rows, E.project(s, {}).draft, E.project(s, p).draft); }""", [sched, official])
            shown = page.eval_on_selector_all('#tabBody .pick', 'l => l.map(e => [+e.querySelector(".num").textContent, e.dataset.team])')
            check(shown == [[r['pick'], r['team']] for r in want if r['round'] == 1], 'round 1 equals the engine')
            traded = sum(r['round'] == 1 and r['team'] != r['original_team'] for r in want)
            check(page.locator('#tabBody .pick .from').count() == traded and 'Later rounds are approximate' in page.inner_text('#tabBody'),
                  f'"from <team>" on {traded} traded picks, later-rounds note')
            check(page.evaluate(NOSCROLL), 'draft: no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'front_office_draft_{w}.png'))

            page.click('#clearBtn'); page.click('#clearBtn')
            tab(page, 'odds')
            page.wait_for_selector('#tabBody .odds-grid')
            check(page.locator('#tabBody tr[data-team]').count() == 32, 'odds: 32 rows')
            check(page.locator('#tabBody .chg.up, #tabBody .chg.down').count() == 0, 'odds: no change without picks')
            page.click('#favBtn')
            page.wait_for_function('document.querySelectorAll("#tabBody .chg.up, #tabBody .chg.down").length > 0')
            txt = page.inner_text('#tabBody').lower()
            check('clinch' not in txt and 'eliminat' not in txt and '>99%' in txt and '<1%' in txt and ' 100%' not in txt and '\t0%' not in txt,
                  'odds: >99% / <1% format, never clinched or eliminated')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), 'odds: no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'front_office_odds_{w}.png'))
            tab(page, 'seeds')
            page.click('#clearBtn'); page.click('#clearBtn')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), 'seeds: no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'front_office_seeds_{w}.png'))
            page.click('#fvCreditsBtn')
            check('nflverse' in page.inner_text('#fvCredits'), 'credits popup')
            page.keyboard.press('Escape')
            ctx.close()

        print('--- draft hand-off')
        ctx = br.new_context(viewport={'width': 1280, 'height': 900})
        page = ctx.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        fresh(page, f'{PAGE}?tool=picker&tab=draft')
        tab(page, 'draft')
        # simulated seasons until round 1 differs from the official order
        for _ in range(5):
            page.click('#clearBtn') if page.locator('#clearBtn:not([disabled])').count() else None
            page.click('#clearBtn') if page.locator('#clearBtn.confirm').count() else None
            page.click('#simBtn')
            shown = page.eval_on_selector_all('#tabBody .pick', 'l => l.map(e => e.dataset.team)')
            moved = [i for i, r in enumerate(official[:32]) if shown[i] != r['team']]
            if moved:
                break
        team = shown[moved[0]]
        page.evaluate('t => localStorage.setItem("fieldview_team", t)', team)
        page.click('#useBtn')
        page.wait_for_url('**/nfl-formation-view.html*')
        page.wait_for_selector('#pickerOrderBar')
        saved = json.loads(page.evaluate(ORDER_KEY))
        sv = saved['order']
        check(saved['version'] == 1 and saved['season'] == sched['season'] and len(sv) == len(official)
              and sorted((r['round'], r['team'], r['original_team']) for r in sv) == sorted((r['round'], r['team'], r['original_team']) for r in official),
              'saved order: same season and picks, new positions')
        mine = [f"R{r['round']} #{r['pick']}" for r in sv if r['team'] == team]
        check(page.locator('#playerSidebar .dp-pick-no').all_text_contents() == mine, f'{team} picks follow the picker order')
        frm = sum(r['team'] == team and r['original_team'] != team for r in sv)
        check(page.locator('#playerSidebar .dp-pick-from').count() == frm, f'"from" labels follow the order ({frm})')
        # manual pick under the picker order: contract and pick number come from it
        page.click('#playerSidebar .dp-pick >> nth=0')
        page.click('#dpList .dp-row >> nth=0')
        page.click('#dpDraftBtn')
        first = next(r for r in sv if r['team'] == team)
        check(f"#{first['pick']}" in page.inner_text('#dpDrafted'), 'manual pick uses the picker pick number')
        # auto-mock follows it too
        page.evaluate('openDraftPanel("auto")')
        page.wait_for_selector('#amStartBtn')
        check(page.locator('#pickerOrderBar').count() == 1, 'banner in the auto-mock panel')
        page.click('#amStartBtn'); page.click('#amStartBtn')
        page.wait_for_function('importState && importState.source === "auto"')
        page.wait_for_timeout(600)
        page.click('#playerSidebar button:has-text("Sim to end")')
        page.wait_for_function('importState.done === true')
        owner = {r['pick']: r['team'] for r in sv}
        mock = page.evaluate(MOCK)
        check(len(mock['picks']) == sum(1 for r in sv if r['round'] <= 3) and all(owner[e['pick']] == e['team'] for e in mock['picks']),
              f"auto-mock drafts in the picker order ({len(mock['picks'])} picks)")
        page.evaluate('openDraftPanel("import")')
        page.wait_for_selector('#dpImportTa')
        check(page.locator('#pickerOrderBar').count() == 1, 'banner in the import panel')
        page.click('#useProjectedBtn')
        check(page.inner_text('#useProjectedBtn').upper() == 'REPLACE CURRENT MOCK DRAFT?' and page.evaluate(ORDER_KEY) is not None,
              'use projected order asks first')
        page.click('#useProjectedBtn')
        page.wait_for_function('!document.getElementById("pickerOrderBar")')
        check(page.evaluate(ORDER_KEY) is None and page.evaluate(MOCK) is None, 'projected order: saved order and mock removed')
        page.evaluate('openDraftPanel("pick")')
        page.wait_for_selector('#playerSidebar .dp-pick-no')
        check(page.locator('#playerSidebar .dp-pick-no').all_text_contents()
              == [f"R{r['round']} #{r['pick']}" for r in official if r['team'] == team], 'official picks are back')
        # an MDH import keeps its own teams under the picker order
        page.evaluate('v => localStorage.setItem("fieldview_nfl_order", v)', json.dumps(saved))
        page.evaluate('localStorage.removeItem("fieldview_nfl_mock")')
        page.goto(f'{BASE}/nfl/nfl-formation-view.html?panel=draft'); page.wait_for_selector('#pickerOrderBar')
        page.evaluate('openDraftPanel("import")'); page.wait_for_selector('#dpImportTa')
        with open('nfl/tests/fixtures/mdh_mock_sample.txt', encoding='utf-8') as f:
            page.fill('#dpImportTa', f.read())
        page.on('dialog', lambda d: d.accept())
        page.click('#playerSidebar button:has-text("Import")')
        page.wait_for_function('importState && importModel')
        check(page.evaluate('importRookies.length > 0 && importModel.entries.filter(x => x.e.team === currentTeam).length === importRookies.length'),
              'import keeps the teams in the file')

        # front office with a mock loaded: two-step, then the mock is deleted
        page.goto(f'{PAGE}?tool=picker&tab=draft'); page.wait_for_selector('#useBtn')
        page.click('#useBtn')
        check(page.inner_text('#useBtn').upper() == 'REPLACE CURRENT MOCK DRAFT?' and page.evaluate(MOCK) is not None, 'hand-off asks before replacing a mock')
        page.click('#useBtn')
        page.wait_for_url('**/nfl-formation-view.html*'); page.wait_for_selector('#pickerOrderBar')
        check(page.evaluate(MOCK) is None, 'old mock deleted')

        print('--- saved order validation')
        traded = copy.deepcopy(saved)
        traded['order'][0]['team'] = traded['order'][1]['team']
        old = dict(saved, season=saved['season'] - 1)
        poisoned = copy.deepcopy(saved)
        poisoned['order'][0]['team'] = XSS
        short = dict(saved, order=saved['order'][:-1])
        for label, raw in (('a trade', json.dumps(traded)), ('another season', json.dumps(old)), ('a team string', json.dumps(poisoned)),
                           ('a missing pick', json.dumps(short)), ('garbage', '{nope'), ('wrong shape', '{"version":1}')):
            page.evaluate('v => localStorage.setItem("fieldview_nfl_order", v)', raw)
            page.goto(f'{BASE}/nfl/nfl-formation-view.html?team={team}&panel=draft'); page.wait_for_selector('#playerSidebar .dp-pick-no')
            check(page.locator('#pickerOrderBar').count() == 0 and page.evaluate(ORDER_KEY) is None and not page.evaluate('window.__xss'),
                  f'saved order with {label}: deleted, official order used')

        print('--- bad storage, missing and poisoned files')
        for label, raw in (('garbage', '{nope'), ('another season', json.dumps({'version': 1, 'season': 1999, 'picks': {'reg': {key_of(open_games[0]): open_games[0]['home']}, 'post': {}}})),
                           ('junk values', json.dumps({'version': 1, 'season': sched['season'], 'picks': {'reg': {key_of(open_games[0]): XSS, XSS: 'BUF', '__proto__': 'x'}, 'post': [1]}})),
                           ('wrong types', json.dumps({'version': 1, 'season': sched['season'], 'picks': 7}))):
            fresh(page)
            page.evaluate('v => localStorage.setItem("fieldview_nfl_picker", v)', raw)
            page.reload(); page.wait_for_selector('#tabBody .card')
            check(page.locator('button.g-team.sel, .g-tie.sel').count() == 0 and not page.evaluate('window.__xss'), f'stored picks with {label}: ignored')

        def serve(pattern, body=None, status=200):
            page.unroute_all()
            page.route(pattern, lambda r: r.fulfill(status=status, content_type='application/json', body=body or ''))

        serve('**/schedule_*.json', status=404)
        page.goto(PAGE); page.wait_for_selector('#noSchedule')
        check('not available' in page.inner_text('#noSchedule'), 'missing schedule file: message')
        serve('**/draft_order.json', status=404)
        fresh(page); tab(page, 'draft')
        check('not available' in page.inner_text('#tabBody') and page.locator('#picksBody button.g-team').count() > 0, 'missing draft order: only that tab')
        for field in ('home', 'away'):
            bad = copy.deepcopy(sched)
            bad['games'][-1][field] = XSS
            serve('**/schedule_*.json', json.dumps(bad))
            page.goto(PAGE); page.wait_for_selector('#noSchedule')
            check(not page.evaluate('window.__xss') and page.locator('img[src="x"]').count() == 0, f'poisoned {field} team: file not used')
        badrows = copy.deepcopy(official)
        badrows[0]['team'] = XSS
        serve('**/draft_order.json', json.dumps(badrows))
        fresh(page); tab(page, 'draft')
        check(not page.evaluate('window.__xss') and 'not available' in page.inner_text('#tabBody'), 'poisoned draft order: not used')

        print('--- coin flip, season states')
        blank = copy.deepcopy(sched)
        for g in blank['games']:
            if 'home_score' in g:
                del g['home_score'], g['away_score']
                g.update(home_win=0.5, margin=0)
        serve('**/schedule_*.json', json.dumps(blank))
        fresh(page)
        check(page.locator('#coinNote').count() == 1, 'coin flip note when nothing separates the teams')

        done = copy.deepcopy(sched)
        for g in done['games']:
            if 'home_score' not in g:
                g.update(home_score=21 if g['home_win'] >= .5 else 14, away_score=14 if g['home_win'] >= .5 else 21)
        serve('**/schedule_*.json', json.dumps(done))
        fresh(page); tab(page, 'bracket')
        check(page.locator('#tabBody button.side').count() == 12 and page.locator('#weekSel').count() == 0 and page.locator('#favBtn').count() == 1,
              'regular season played: no games to pick, bracket open')
        page.click('#favBtn')
        check(page.locator('#champion').count() == 1, 'favorites fill the playoffs')
        post = page.evaluate("""s => { const E = SeasonEngine, f = E.fill(s, { reg: {}, post: {} }, 'favorites');
          return E.project(s, f).bracket.rounds.flatMap((r, i) => r.map(g => ({ type: E.ROUNDS[i], week: 19 + i, date: '2027-01-10', time: null,
            home: g.hi, away: g.lo, neutral: i === 3, home_score: g.winner === g.hi ? 27 : 17, away_score: g.winner === g.hi ? 17 : 27 }))); }""", done)
        full = dict(done, games=done['games'] + post)
        serve('**/schedule_*.json', json.dumps(full))
        fresh(page); tab(page, 'bracket')
        check(page.locator('#champion').count() == 1 and page.locator('#tabBody button.side').count() == 0 and page.locator('.match.real').count() == 13
              and page.locator('#favBtn, #simBtn, #clearBtn').count() == 0, 'everything played: read-only bracket, no pick buttons')
        tab(page, 'draft')
        check(page.locator('#tabBody .pick').count() == 32, 'everything played: draft order')
        page.unroute_all()

        print('--- links')
        page.goto(f'{BASE}/nfl/nfl-formation-view.html')
        check(page.locator('header a.view-btn[href="front-office.html"]').count() == 1, 'FormationView links to Front Office')
        page.goto(f'{BASE}/nfl/review.html')
        check(page.locator('header a.view-btn[href="front-office.html"]').count() == 1, 'ReView links to Front Office')
        page.goto(f'{BASE}/index.html')
        visible = lambda: page.locator('.cards .view-card:visible').count()
        check(visible() == 3 and page.locator('#officeCard').is_visible(), 'home: NFL has a third card')
        page.screenshot(path=os.path.join(SHOTS, 'front_office_home.png'))
        for sport in ('Nba', 'Mlb', 'Nhl', 'Epl', 'Mls'):
            page.click(f'#sportBtn{sport}')
            check(visible() == 2, f'home: {sport.upper()} unchanged (2 cards)')
        ctx.close()
        br.close()
    check(not errors, f'no page errors {errors[:3]}')
    print(f'{len(fails)} failed')
    sys.exit(bool(fails))


main()
