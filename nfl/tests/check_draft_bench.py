"""Playwright check: draft-to-bench flow for hand-drafted rookies (FormationView, Pick players mode).
Run from the repo root with `python -m http.server 8765` up. Real data, 1280x900 + 1920x1080. Screenshots -> nfl/tests/screens/.

Asserts: clicking a board row selects it (highlight + Draft button); Draft puts him on the BENCH (Drafted list, sub lists,
?draft=...:bench); swapping him in starts him; subbing him back out returns him to the bench (not gone); a rookie dropped on a
gold slot still starts there; a rookie replaced by another rookie goes to the bench; Reset sends rookies back where they were
drafted (bench stays bench); ?draft= round-trips (bench and slot entries, old links without bench); Remove rookie removes him;
import mode still auto-places; no console errors, no page scroll.
Usage: fieldview_env\\Scripts\\python.exe nfl/tests/check_draft_bench.py [base_url]
"""
import os, sys
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8765').rstrip('/')
URL = BASE + '/nfl/nfl-formation-view.html'
HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, 'screens'); os.makedirs(SHOTS, exist_ok=True)
FIX = open(os.path.join(HERE, 'fixtures', 'mdh_mock_sample.txt'), encoding='utf-8').read()
TEAM = 'NYJ'
fails = []


def check(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        fails.append(msg)


def load(page, qs):
    page.goto(f'{URL}?{qs}')
    page.wait_for_selector('#playersLayer .player-node')
    page.wait_for_function('document.querySelectorAll("#needsChips .ns-chip").length === 3')


def state(page):
    """[[pick, name, slot or None, draftSlot], ...] for the hand-drafted rookies, plus the URL's draft param."""
    return page.evaluate("""() => ({ rk: rookieEntries().map(({ slot, r }) => [r.pick, r.prospect_id, slot, r.draftSlot]),
        onField: manualRookies.filter(r => onFieldSlot(r.id)).map(r => [r.prospect_id, onFieldSlot(r.id)]),
        url: new URLSearchParams(location.search).get('draft') })""")


def drafted_rows(page):
    return page.evaluate("[...document.querySelectorAll('#dpDrafted .dp-haul')].map(n => n.querySelector('.dp-haul-st').textContent)")


with sync_playwright() as pw:
    b = pw.chromium.launch()
    for (w, h) in [(1280, 900), (1920, 1080)]:
        tag = f'{w}x{h}'
        page = b.new_page(viewport={'width': w, 'height': h})
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        page.route('**/googletagmanager.com/**', lambda r: r.abort())
        load(page, f'team={TEAM}')
        page.evaluate("localStorage.removeItem('fieldview_nfl_mock'); localStorage.setItem('fieldview_nfl_sidebar', 'on')")
        load(page, f'team={TEAM}')

        picks = page.evaluate(f"async () => {{ await loadDraftData(); return draftData.order.filter(o => o.team === '{TEAM}' && o.round <= 7).map(o => o.pick); }}")
        check(len(picks) >= 3, f'{tag} {TEAM} has 3+ picks ({picks[:5]})')
        p1, p2, p3 = picks[0], picks[1], picks[2]

        # ---- 1. select a CB on the board via real clicks, then Draft -> bench
        page.click('#draftBtn')
        page.click('#draftMenu >> text=Pick players')
        page.wait_for_selector('.dp-pick')
        page.click(f'.dp-pick[onclick="selectDraftPick({p1})"]')
        page.select_option('.dp-ctrls select', 'CB')
        page.wait_for_selector('#dpList .dp-row')
        first = page.locator('#dpList .dp-row').first
        cb_name = first.locator('.dp-nm').evaluate('n => n.firstChild.textContent')
        first.click()
        check(page.locator('#dpList .dp-row.sel').count() == 1, f'{tag} clicking a board row selects it')
        check(page.locator('#dpList .dp-row.sel .dp-row-draft').count() == 1 and page.locator('#dpDraftBtn').count() == 1,
              f'{tag} selected row shows a Draft button (row + banner)')
        check(page.locator('#playersLayer .player-node.drop-target').count() > 0, f'{tag} gold eligible-slot targets still shown')
        page.locator('#dpList .dp-row.sel .dp-row-draft').click()
        st = state(page)
        check(len(st['rk']) == 1 and st['rk'][0][2] is None and st['rk'][0][3] is None, f'{tag} Draft puts {cb_name} on the bench {st["rk"]}')
        check(st['url'] and st['url'].endswith(':bench'), f'{tag} URL ?draft= ends with :bench ({st["url"]})')
        check(drafted_rows(page) == ['bench'], f'{tag} Drafted list shows him on the bench {drafted_rows(page)}')
        check(page.locator('#playersLayer .player-node.drop-target').count() == 0, f'{tag} targets cleared after drafting')
        cb_id = page.evaluate("manualRookies[0].id")
        cb_slot = page.evaluate("[...document.querySelectorAll('#playersLayer .player-node')].map(n => n.dataset.pos).find(p => /^CB/.test(p) || p === 'LCB' || p === 'RCB')")
        check(cb_slot is not None, f'{tag} a CB slot exists ({cb_slot})')
        in_pool = page.evaluate(f"getSubCandidates('{cb_slot}').some(c => c.id === '{cb_id}')")
        check(in_pool, f'{tag} bench rookie is in the {cb_slot} sub pool')
        # sidebar-OFF dropdown has him too (with the R · PROJ marker)
        dd = page.evaluate(f"buildSubDropdown('{cb_slot}', getStarter('{cb_slot}'))")
        check('R · PROJ' in dd and cb_name.split(' ')[-1] in dd, f'{tag} bench rookie in the sub dropdown with R · PROJ')
        page.screenshot(path=os.path.join(SHOTS, f'draft_bench_{tag}.png'))

        # ---- 2. swap him in from the sidebar (real clicks)
        page.click(f'#playersLayer .player-node[data-pos="{cb_slot}"] .p-card')
        page.wait_for_selector('#playerSidebar.open .sb-sub')
        page.locator('#playerSidebar .sb-sub', has_text=cb_name).first.click()
        page.click('#playerSidebar >> text=Swap in')
        st = state(page)
        check(st['onField'] == [[st['rk'][0][1], cb_slot]], f'{tag} swap in starts him at {cb_slot} {st["onField"]}')
        check(st['url'].endswith(':' + cb_slot), f'{tag} URL now has his slot ({st["url"]})')
        check(page.evaluate("document.getElementById('resetStartersBtn').style.display !== 'none'"), f'{tag} Reset shown (rookie moved off the bench)')

        # ---- 3. sub him back out -> back to the bench, not gone
        vet = page.evaluate(f"getSubCandidates('{cb_slot}').find(c => !c.isRookie).id")
        page.evaluate(f"selectSub('{cb_slot}', '{vet}')")
        st = state(page)
        check(len(st['rk']) == 1 and st['rk'][0][2] is None, f'{tag} subbed out -> back on the bench (still drafted) {st["rk"]}')
        check(st['url'].endswith(':bench'), f'{tag} URL back to :bench')
        check(page.evaluate(f"getSubCandidates('{cb_slot}').some(c => c.id === '{cb_id}')"), f'{tag} he is a sub option again')

        # ---- 4. drop-on-slot still works (an EDGE onto a gold slot, real click)
        page.evaluate(f"openDraftPanel('pick')")
        page.wait_for_selector('.dp-pick')
        page.click(f'.dp-pick[onclick="selectDraftPick({p2})"]')
        page.select_option('.dp-ctrls select', 'EDGE')
        page.wait_for_selector('#dpList .dp-row')
        page.locator('#dpList .dp-row').first.click()
        tgt = page.locator('#playersLayer .player-node.drop-target').first
        edge_slot = tgt.get_attribute('data-pos')
        tgt.locator('.p-card').click()
        st = state(page)
        edge = [r for r in st['rk'] if r[0] == p2]
        check(edge and edge[0][2] == edge_slot and edge[0][3] == edge_slot, f'{tag} drop-on-slot starts the EDGE at {edge_slot} {edge}')
        check(sorted(drafted_rows(page)) == sorted(['bench', 'starting at ' + edge_slot]), f'{tag} Drafted list: {drafted_rows(page)}')

        # ---- 5. a starting rookie replaced by ANOTHER rookie goes to the bench
        page.evaluate(f"openDraftPanel('pick')")
        page.wait_for_selector('.dp-pick')
        page.evaluate(f"selectDraftPick({p3})")
        p3id = page.evaluate("draftBoardRows().find(p => p.standard_pos === 'EDGE').prospect_id")
        page.evaluate(f"selectDraftProspect('{p3id}'); placeRookieFromPanel('{edge_slot}')")
        st = state(page)
        old = [r for r in st['rk'] if r[0] == p2][0]
        new = [r for r in st['rk'] if r[0] == p3][0]
        check(old[2] is None and old[3] is None and new[2] == edge_slot, f'{tag} drafted over -> the first EDGE is on the bench {old} / {new}')

        # ---- 6. vet sub over a rookie, then Reset: rookies go back where drafted, bench stays bench
        vet = page.evaluate(f"getSubCandidates('{edge_slot}').find(c => !c.isRookie).id")
        page.evaluate(f"selectSub('{edge_slot}', '{vet}')")
        check(state(page)['rk'] and [r for r in state(page)['rk'] if r[0] == p3][0][2] is None, f'{tag} vet sub benches the starting rookie')
        page.click('#resetStartersBtn')
        st = state(page)
        check(sorted([(r[0], r[2]) for r in st['rk']]) == sorted([(p1, None), (p2, None), (p3, edge_slot)]),
              f'{tag} Reset: drafted-to-slot rookie back at {edge_slot}, bench rookies stay on the bench {st["rk"]}')
        check(page.evaluate("document.getElementById('resetStartersBtn').style.display === 'none'"), f'{tag} Reset hidden after reset')

        # ---- 7. ?draft= round trip (reload), then an old-style link without bench
        url = page.url
        page.goto(url)
        page.wait_for_selector('#playersLayer .player-node')
        page.wait_for_function('manualRookies.length === 3')
        st2 = state(page)
        check(sorted(st2['rk']) == sorted(st['rk']), f'{tag} ?draft= round-trips bench + slot entries')
        old_link = f'{p3}:{p3id}:{edge_slot}'
        page.goto(f'{URL}?team={TEAM}&draft={old_link}')
        page.wait_for_selector('#playersLayer .player-node')
        page.wait_for_function('manualRookies.length === 1')
        check(state(page)['rk'] == [[p3, p3id, edge_slot, edge_slot]], f'{tag} old ?draft= link without bench still starts him')
        page.goto(f'{URL}?team={TEAM}&draft={p3}:{p3id}:QB')
        page.wait_for_selector('#playersLayer .player-node')
        page.wait_for_function('manualRookies.length === 1')
        check(state(page)['rk'] == [[p3, p3id, None, None]], f'{tag} ineligible slot in ?draft= -> bench')

        # ---- 8. Remove rookie (sidebar button) removes him from the roster
        page.goto(f'{URL}?team={TEAM}&draft={old_link}')
        page.wait_for_selector('#playersLayer .player-node')
        page.wait_for_function('manualRookies.length === 1')
        page.click(f'#playersLayer .player-node[data-pos="{edge_slot}"] .p-card')
        page.click('#playerSidebar >> text=Remove rookie')
        check(page.evaluate('manualRookies.length') == 0 and state(page)['url'] is None, f'{tag} Remove rookie removes him (and the URL param)')
        check(page.evaluate('document.documentElement.scrollHeight <= innerHeight + 1'), f'{tag} no page scroll')

        # ---- 9. team switch clears hand-drafted rookies (bench ones too)
        page.goto(f'{URL}?team={TEAM}&draft={p1}:{cb_id[3:]}:bench')
        page.wait_for_selector('#playersLayer .player-node')
        page.wait_for_function('manualRookies.length === 1')
        page.evaluate("selectTeam('BUF')")
        page.wait_for_function("currentTeam === 'BUF'")
        check(page.evaluate('manualRookies.length') == 0, f'{tag} team switch clears bench rookies')

        # ---- 10. import mode unchanged
        page.evaluate("openDraftPanel('import')"); page.wait_for_selector('#dpImportTa'); page.fill('#dpImportTa', FIX); page.evaluate("doImport()")
        page.wait_for_function('importRookies.length > 0')
        imp = page.evaluate("({ n: importRookies.length, placed: Object.keys(autoPlaced).length, url: new URLSearchParams(location.search).get('draft'), manual: manualRookies.length })")
        check(imp['n'] > 0 and imp['url'] is None and imp['manual'] == 0, f'{tag} import loads rookies, no ?draft=, no manual rookies {imp}')
        page.evaluate("clearImport()")
        check(not errs, f'{tag} no console/page errors {errs[:3]}')
        page.close()
    b.close()

print('\n%d failure(s)' % len(fails))
sys.exit(1 if fails else 0)
