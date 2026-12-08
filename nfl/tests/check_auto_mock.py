"""Playwright check: NFL draft auto-mock (FormationView, Draft -> Auto-mock).
Run from the repo root with `python -m http.server 8765` up. Real data. Screenshots -> nfl/tests/screens/.

Part 1 (sanity, headless in the page): N seeded full 7-round drafts with no user team. Prints per-round position counts, how many
consensus top-10 prospects go after pick 20, mean / biggest reach (pick - rank) by round, QBs taken in rounds 1-3 by teams whose QB
need (before the pick, earlier mock picks counted) is under 20, and the run time per draft. Asserts only that every draft fills
every pick with distinct prospects and that a seed reproduces.
Part 2 (interactive, 1280x900 + 1920x1080): start as LV (rounds 1-3), sim to LV's pick, draft to the bench, sim to end; switch to
3 other teams through the draft list (auto-placed rookies on the field, haul grades); undo goes back to LV's pick; the same seed
and the same user pick reproduce the draft; Clear draft resets; no console errors, no page scroll.
Usage: fieldview_env\\Scripts\\python.exe nfl/tests/check_auto_mock.py [base_url] [sims]
"""
import os, sys, json
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8765').rstrip('/')
SIMS = int(sys.argv[2]) if len(sys.argv) > 2 else 200
URL = BASE + '/nfl/nfl-formation-view.html'
HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, 'screens'); os.makedirs(SHOTS, exist_ok=True)
fails = []


def check(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        fails.append(msg)


SANITY = """async (n) => {
  await loadDraftData();
  const groups = NEED_GROUPS, R = 7;
  const posCount = Array.from({ length: R }, () => Object.fromEntries(groups.map(g => [g, 0])));
  const reach = Array.from({ length: R }, () => ({ sum: 0, n: 0, min: 1e9 }));
  let top10late = 0, qbLowNeed = 0, qbLowList = [], bad = 0, ms = 0;
  for (let seed = 1; seed <= n; seed++) {
    const t0 = performance.now();
    const picks = autoSimHeadless(seed, 7);
    ms += performance.now() - t0;
    if (picks.length !== autoOrder({ max_round: 7 }).length || new Set(picks.map(e => e.prospect_id)).size !== picks.length) bad++;
    const rk = {};
    for (const e of picks) {
      const pr = draftData.byId[e.prospect_id], r = rankOf(pr), g = e.posRaw;
      posCount[e.round - 1][g]++;
      if (r != null) { const d = e.pick - r, x = reach[e.round - 1]; x.sum += d; x.n++; x.min = Math.min(x.min, d); }
      if (pr.consensus_rank != null && pr.consensus_rank <= 10 && e.pick > 20) top10late++;
      if (g === 'QB' && e.round <= 3) {
        const need = computeNeeds({ team: e.team, rookies: rk[e.team] || [] }).byGroup.QB.score;
        if (need < 20) { qbLowNeed++; if (qbLowList.length < 12) qbLowList.push(`seed ${seed} #${e.pick} ${e.team} ${e.name} (QB need ${need})`); }
      }
      (rk[e.team] = rk[e.team] || []).push(autoRookie(e));
    }
  }
  return { n, bad, msPer: ms / n,
    pos: posCount.map(c => Object.fromEntries(Object.entries(c).map(([g, v]) => [g, +(v / n).toFixed(2)]))),
    reach: reach.map(x => ({ mean: +(x.sum / x.n).toFixed(1), biggest: x.min })),
    top10late: top10late / n, top10lateTotal: top10late, qbLowNeed: qbLowNeed / n, qbLowNeedTotal: qbLowNeed, qbLowList };
}"""


def load(page, qs):
    page.goto(f'{URL}?{qs}')
    page.wait_for_selector('#playersLayer .player-node')
    page.wait_for_function('document.querySelectorAll("#needsChips .ns-chip").length === 3')


def wait_idle(page):
    page.wait_for_function('!autoBusy && draftOpen && document.querySelector("#amStatus") && !/Simulating/.test(document.querySelector("#amStatus").textContent)')


def snapshot(page):
    return page.evaluate("importState && importState.picks.map(e => e.pick + ':' + e.team + ':' + e.prospect_id).join(',')")


with sync_playwright() as pw:
    b = pw.chromium.launch()
    # ── Part 1: sanity ──
    page = b.new_page(viewport={'width': 1280, 'height': 900})
    page.route('**/googletagmanager.com/**', lambda r: r.abort())
    load(page, 'team=LV')
    res = page.evaluate(SANITY, SIMS)
    check(res['bad'] == 0, f"{SIMS} drafts: every pick filled with distinct prospects ({res['bad']} bad)")
    print(f"\nSANITY ({SIMS} seeded 7-round drafts, no user team), {res['msPer']:.0f} ms per draft")
    for i, c in enumerate(res['pos']):
        print(f"  R{i + 1} positions (mean per draft): " + ', '.join(f'{g} {v}' for g, v in c.items()))
    for i, x in enumerate(res['reach']):
        print(f"  R{i + 1} pick - rank: mean {x['mean']}, biggest reach {x['biggest']}")
    print(f"  consensus top-10 going after pick 20: {res['top10late']:.3f} per draft ({res['top10lateTotal']} in {SIMS})")
    print(f"  QBs in R1-3 by teams with QB need < 20: {res['qbLowNeed']:.3f} per draft ({res['qbLowNeedTotal']} in {SIMS})")
    for l in res['qbLowList']:
        print('    ' + l)
    same = page.evaluate("autoSimHeadless(42, 3).map(e => e.prospect_id).join() === autoSimHeadless(42, 3).map(e => e.prospect_id).join()")
    diff = page.evaluate("autoSimHeadless(42, 3).map(e => e.prospect_id).join() !== autoSimHeadless(43, 3).map(e => e.prospect_id).join()")
    check(same and diff, 'same seed reproduces, another seed differs')
    page.close()

    # ── Part 2: interactive ──
    for (w, h) in [(1280, 900), (1920, 1080)]:
        tag = f'{w}x{h}'
        page = b.new_page(viewport={'width': w, 'height': h})
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        page.route('**/googletagmanager.com/**', lambda r: r.abort())
        load(page, 'team=LV')
        page.evaluate("localStorage.removeItem('fieldview_nfl_mock'); localStorage.setItem('fieldview_nfl_sidebar', 'on')")
        load(page, 'team=LV')
        page.click('#draftBtn')
        page.click('#draftMenu button:has-text("Auto-mock")')
        page.wait_for_selector('#amStartBtn')
        check(page.locator('.am-team.on').all_inner_texts() == ['LV'], f'{tag} setup defaults to the loaded team')
        page.click('#amStartBtn')
        wait_idle(page)
        lv_pick = page.evaluate("autoNextRow(importState).pick")
        first_lv = page.evaluate("draftData.order.find(o => o.team === 'LV').pick")
        check(lv_pick == first_lv and page.evaluate('currentTeam') == 'LV', f'{tag} sim stops at LV pick #{lv_pick}')
        check(page.evaluate('importState.picks.length') == lv_pick - 1, f'{tag} CPU made the {lv_pick - 1} picks before it')
        check(page.locator('#dpList .dp-row').count() > 0 and 'On the clock' in page.inner_text('#amStatus'), f'{tag} board shown, on the clock')
        taken = page.evaluate("importState.picks.map(e => e.prospect_id)")
        board_ids = page.evaluate("draftBoardRows().map(p => p.prospect_id)")
        check(not set(taken) & set(board_ids), f'{tag} board hides prospects already taken')
        page.locator('#dpList .dp-row').first.click()
        chosen = page.evaluate('draftSel.prospect')
        page.click('#dpDraftBtn')
        wait_idle(page)
        e = page.evaluate(f"importState.picks.find(e => e.pick === {lv_pick})")
        check(e and e['user'] and e['prospect_id'] == chosen and e['team'] == 'LV', f'{tag} LV pick recorded as a user pick')
        check(page.evaluate(f"importRookies.some(r => r.prospect_id === '{chosen}')"), f'{tag} pick is an LV rookie (bench or auto-placed)')
        page.screenshot(path=os.path.join(SHOTS, f'automock_lv_pick_{tag}.png'))
        page.click('.am-ctrls button:has-text("Sim to end")')
        wait_idle(page)
        total = page.evaluate('autoOrder(importState).length')
        check(page.evaluate('importState.done') and page.evaluate('importState.picks.length') == total, f'{tag} sim to end fills all {total} picks')
        check(page.locator('.am-row').count() == total and page.locator('.am-row.user').count() == 1, f'{tag} draft list has every pick, 1 highlighted')
        check(page.evaluate("JSON.parse(localStorage.getItem('fieldview_nfl_mock')).source") == 'auto', f'{tag} saved through the import path (source auto)')
        full = snapshot(page)
        seed = page.evaluate('importState.seed')
        # other teams through the draft list
        for t in ['NYJ', 'TEN', 'DAL']:
            page.locator(f'.am-row:has(.am-tm:text-is("{t}"))').first.click()
            page.wait_for_function(f"currentTeam === '{t}' && draftOpen && draftMode === 'auto'")
            n_rk = page.evaluate('importRookies.length')
            placed = page.evaluate("importRookies.filter(r => onFieldSlot(r.id)).length")
            page.evaluate("openDraftPanel('import')")
            page.wait_for_selector('.dp-haul')
            grades = page.locator('.dp-haul .dp-grade').count()
            check(n_rk > 0 and grades == n_rk, f'{tag} {t}: {n_rk} rookies, {placed} auto-placed on the field, {grades} haul grades')
            page.screenshot(path=os.path.join(SHOTS, f'automock_{t}_{tag}.png'))
            page.evaluate("openDraftPanel('auto')")
            wait_idle(page)
        # undo: back to and including LV's pick
        page.click('.am-ctrls button:has-text("Undo last pick")')
        page.wait_for_function("currentTeam === 'LV' && draftOpen && !autoBusy && document.querySelector('#amStatus')")
        check(page.evaluate('importState.picks.length') == lv_pick - 1 and page.evaluate('autoNextRow(importState).pick') == lv_pick,
              f'{tag} undo returns to LV pick #{lv_pick}')
        # same seed + same user pick = same draft
        page.evaluate(f"(() => {{ draftSel.prospect = '{chosen}'; autoUserDraft(null); }})()")
        page.click('.am-ctrls button:has-text("Sim to end")')
        wait_idle(page)
        check(snapshot(page) == full and page.evaluate('importState.seed') == seed, f'{tag} same seed + same user pick reproduces the draft')
        # New draft = new seed
        page.click('#amStartBtn')
        wait_idle(page)
        check(page.evaluate('importState.seed') != seed, f'{tag} New draft uses a new seed')
        scroll = page.evaluate('document.documentElement.scrollHeight - window.innerHeight')
        check(scroll <= 0, f'{tag} no page scroll ({scroll}px)')
        # Clear draft (header, two-step)
        page.click('#clearDraftBtn'); page.click('#clearDraftBtn')
        page.wait_for_function('importState === null')
        check(page.evaluate("localStorage.getItem('fieldview_nfl_mock')") is None and page.evaluate('importRookies.length') == 0,
              f'{tag} Clear draft removes the auto-mock')
        check(not errs, f'{tag} no console errors ({errs[:3]})')
        page.close()
    b.close()

print(f'\n{len(fails)} failure(s)')
sys.exit(1 if fails else 0)
