"""Playwright check: empty-slot fill-in (FormationView).
Run from the repo root with `python -m http.server 8765` up. Real data, 1280x900 + 1920x1080. Screenshots -> nfl/tests/screens/.

Asserts: every team x offense (11/12) x defense (base/nickel) has no empty slot unless no eligible healthy player exists; nobody is
on the field twice; a fill-in is healthy, not on the field elsewhere and allowed in the slot; MIN nickel shows a fill-in at NB with
the muted italic label, its title and the sidebar note; a manual sub at the slot replaces the fill-in and Reset brings it back;
no console errors. Prints every team/slot that uses a fill-in.
Usage: fieldview_env\\Scripts\\python.exe nfl/tests/check_fill_in.py [base_url]
"""
import os, sys
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else 'http://localhost:8765').rstrip('/')
URL = BASE + '/nfl/nfl-formation-view.html'
HERE = os.path.dirname(os.path.abspath(__file__))
SHOTS = os.path.join(HERE, 'screens'); os.makedirs(SHOTS, exist_ok=True)
fails = []


def check(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        fails.append(msg)


SWEEP = """async () => {
  const out = [];
  for (const t of Object.keys(TEAMS)) {
    await selectTeam(t);
    const is34 = /3-4/.test(teamData.base_defense || '');
    for (const off of ['11', '12']) for (const def of is34 ? ['base34', 'nickel34'] : ['base43', 'nickel']) {
      currentOffPersonnel = off; currentDefPersonnel = def; renderFormation();
      const slots = currentSlotKeys();
      const ids = slots.map(getStarter).filter(Boolean).map(p => p.id);
      const empty = slots.filter(s => !getStarter(s)).map(s => {
        const allowed = slotPositions(s, null);
        const avail = teamData.players.filter(p => !p.injured && !ids.includes(p.id) && allowed.includes(p.standard_pos)).length;
        return [s, avail];
      });
      const fills = Object.entries(fillIns).filter(([s, p]) => getStarter(s) === p).map(([s, p]) => ({ slot: s, name: p.name, pos: p.standard_pos,
        madden: p.madden, injured: !!p.injured, allowed: slotPositions(s, null).includes(p.standard_pos) }));
      out.push({ t, off, def, dup: ids.length - new Set(ids).size, empty, fills, cards: document.querySelectorAll('#playersLayer .player-node').length, slots: slots.length });
    }
  }
  return out;
}"""

with sync_playwright() as pw:
    b = pw.chromium.launch()
    for (w, h) in [(1280, 900), (1920, 1080)]:
        tag = f'{w}x{h}'
        page = b.new_page(viewport={'width': w, 'height': h})
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        page.on('console', lambda m: errs.append(m.text) if m.type == 'error' else None)
        page.route('**/googletagmanager.com/**', lambda r: r.abort())
        page.goto(URL + '?team=MIN')
        page.wait_for_selector('#playersLayer .player-node')
        page.evaluate("localStorage.removeItem('fieldview_nfl_mock'); localStorage.setItem('fieldview_nfl_sidebar', 'on')")

        res = page.evaluate(SWEEP)
        seen = set()
        for r in res:
            check(r['dup'] == 0, f"{tag} {r['t']} {r['off']}/{r['def']}: nobody on the field twice")
            for s, avail in r['empty']:
                check(avail == 0, f"{tag} {r['t']} {r['off']}/{r['def']}: {s} empty only because no eligible player ({avail} available)")
            check(r['cards'] == r['slots'] - len(r['empty']), f"{tag} {r['t']} {r['off']}/{r['def']}: one card per filled slot ({r['cards']}/{r['slots']})")
            for f in r['fills']:
                check(not f['injured'] and f['allowed'], f"{tag} {r['t']} {r['def']} fill-in {f['slot']} {f['name']} healthy and eligible")
                key = (r['t'], r['off'], r['def'], f['slot'], f['name'], f['pos'], f['madden'])
                if w == 1280 and key not in seen:
                    seen.add(key)
                    print(f"  FILL-IN {r['t']} off {r['off']} def {r['def']}: {f['slot']} <- {f['name']} ({f['pos']}, {f['madden']})")

        # MIN nickel: the fill-in is drawn with the marker and the sidebar note
        page.goto(URL + '?team=MIN&def=nickel34')
        page.wait_for_selector('#playersLayer .player-node[data-pos="NB"]')
        bar = page.locator('#playersLayer .player-node[data-pos="NB"] .p-pos-bar')
        check('fill' in (bar.get_attribute('class') or ''), f'{tag} MIN nickel NB label has the fill-in class')
        check(bar.get_attribute('title') == 'No NB listed on the depth chart; best available fill-in', f'{tag} MIN NB title')
        style = page.evaluate("getComputedStyle(document.querySelector('#playersLayer .player-node[data-pos=NB] .p-pos-bar')).fontStyle")
        check(style == 'italic', f'{tag} MIN NB label italic')
        nb = page.evaluate("getStarter('NB').name")
        print(f'  MIN NB fill-in: {nb}')
        page.locator('#playersLayer .player-node[data-pos="NB"] .p-card').click()
        page.wait_for_selector('#playerSidebar.open')
        check('best available fill-in' in page.inner_text('#playerSidebar'), f'{tag} MIN NB sidebar shows the fill-in note')
        page.screenshot(path=os.path.join(SHOTS, f'fillin_min_nickel_{tag}.png'))
        # a manual sub replaces the fill-in; Reset brings him back
        sub = page.evaluate("getSubCandidates('NB')[0].id")
        page.evaluate(f"selectSub('NB', '{sub}')")
        check(page.evaluate("getStarter('NB').id") == sub and 'fill' not in (bar.get_attribute('class') or ''),
              f'{tag} manual sub at NB replaces the fill-in')
        page.evaluate('resetStarters()')
        check(page.evaluate("getStarter('NB').name") == nb, f'{tag} Reset restores the fill-in')
        # a manual sub that takes the fill-in elsewhere: NB picks the next best, nobody twice
        page.evaluate("(() => { const p = getStarter('NB'); const s = currentSlotKeys().find(k => k !== 'NB' && slotPositions(k).includes(p.standard_pos)); if (s) selectSub(s, p.id); })()")
        ids = page.evaluate("currentSlotKeys().map(getStarter).filter(Boolean).map(p => p.id)")
        check(len(ids) == len(set(ids)) and page.evaluate("!!getStarter('NB')"), f'{tag} moving the fill-in elsewhere refills NB, nobody twice')
        page.evaluate('resetStarters()')
        check(not errs, f'{tag} no console errors ({errs[:3]})')
        page.close()
    b.close()

print(f'\n{len(fails)} failure(s)')
sys.exit(1 if fails else 0)
