"""nfl/season-engine.js must agree with nfl/scripts/simulate_season.py, and its pick logic must hold.

Runs the engine in headless Chromium (no server needed). Uses the committed schedule and draft order,
plus games.csv (downloaded, or pass a local path).
"""
import json
import os
import random
import sys

import numpy as np
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'scripts'))
import simulate_season as S

DATA = os.path.join(HERE, '..', 'data')
text = open(sys.argv[1], encoding='utf-8').read() if len(sys.argv) > 1 else __import__('requests').get(S.URL, timeout=60).text
G = S.load_games(text)
index = json.load(open(os.path.join(DATA, 'review', 'index.json'), encoding='utf-8'))
SCHED = json.load(open(os.path.join(DATA, 'review', f"schedule_{index['season']}.json"), encoding='utf-8'))
ORDER = json.load(open(os.path.join(DATA, 'draft_order.json'), encoding='utf-8'))
fails = []


def ok(cond, label):
    print(('PASS ' if cond else 'FAIL ') + label)
    if not cond:
        fails.append(label)


def py_seeds(games, coin):
    win, cnt, net = np.zeros((32, 32)), np.zeros((32, 32)), np.zeros(32)
    for g in games:
        h, a, m = S.IX[g['home']], S.IX[g['away']], g['margin']
        v = 0.5 if m == 0 else float(m > 0)
        cnt[h, a] += 1; cnt[a, h] += 1
        win[h, a] += v; win[a, h] += 1 - v
        net[h] += m; net[a] -= m
    return [[S.TEAMS[t] for t in c] for c in S.seed(S.Table(win, cnt, net, np.array(coin)))]


rnd = random.Random(7)
cases, labels = [], []
for y in range(2002, 2026):
    cases.append(dict(games=[dict(home=S.TEAMS[g['h']], away=S.TEAMS[g['a']], margin=g['margin']) for g in G
                             if g['season'] == y and g['type'] == 'REG' and g['margin'] is not None],
                      coin=[rnd.random() for _ in range(32)]))
    labels.append(str(y))
reg = [g for g in SCHED['games'] if g['type'] == 'REG']
for k in range(400):                     # random seasons, many ties in the standings, some unfinished
    some = [g for g in reg if g['week'] <= (18 if k % 2 else rnd.randint(4, 17))]
    cases.append(dict(games=[dict(home=g['home'], away=g['away'], margin=rnd.choice([-7, -3, -3, 0, 3, 3, 10]) if rnd.random() < .97 else 0)
                             for g in some], coin=[rnd.random() for _ in range(32)]))
    labels.append(f'random {k}')

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.add_script_tag(path=os.path.join(HERE, '..', 'season-engine.js'))
    js = lambda code, arg=None: page.evaluate(code, arg)

    got = js('cases => cases.map(c => SeasonEngine.seedIdx(SeasonEngine.table(c.games, c.coin)).map(x => x.map(i => SeasonEngine.TEAMS[i])))', cases)
    bad = [l for l, c, g in zip(labels, cases, got) if py_seeds(c['games'], c['coin']) != g]
    ok(not bad, f'all {len(cases)} seasons seeded exactly like Python (16 clubs per conference) {bad[:5]}')

    # last season's bracket and draft order, from its real results
    y = 2025
    past = dict(season=y, hfa=1.8, sd=13.2, ratings={t: 0 for t in S.TEAMS},
                games=[dict(type=g['type'], week=g['week'], away=S.TEAMS[g['a']], home=S.TEAMS[g['h']], neutral=g['neutral'],
                            away_score=0, home_score=g['margin']) for g in G if g['season'] == y and g['margin'] is not None])
    r = js('s => SeasonEngine.project(s, {})', past)
    real = {t: {frozenset((g['home'], g['away'])) for g in past['games'] if g['type'] == t} for t in ('WC', 'DIV', 'CON', 'SB')}
    ok(all({frozenset((g['hi'], g['lo'])) for g in rd} == real[t] for rd, t in zip(r['bracket']['rounds'], real)), '2025 bracket: every real matchup')
    ok(r['bracket']['champion'] == 'SEA', '2025 champion SEA')
    want = [S.TEAMS[i] for i in S.simulate(G, y, None, sims=5)['picks'].argmax(0)]
    ok(r['draft'] == want, '2025 draft order equals Python')

    # this season: fill, keep picks, prune, bracket consistency
    r = js("""s => { const E = SeasonEngine, open = s.games.filter(g => g.type === 'REG' && !E.played(g));
      const first = open[0], keep = first ? { [E.gameKey(first)]: 'TIE' } : {};
      const fav = E.fill(s, { reg: {}, post: {} }, 'favorites'), sim = E.fill(s, { reg: keep, post: {} }, E.rng(5)), sim2 = E.fill(s, { reg: keep, post: {} }, E.rng(5));
      const a = E.project(s, fav), b = E.project(s, sim), none = E.project(s, {});
      const junk = E.prune(s, { reg: { 'nope': 'BUF', ...(first ? { [E.gameKey(first)]: 'XXX' } : {}) }, post: { 'WC:AAA-BBB': 'AAA' } });
      return { open: open.length, a, b, none, junk, same: JSON.stringify(sim) === JSON.stringify(sim2), kept: !first || sim.reg[E.gameKey(first)] === 'TIE',
        pruned: JSON.stringify(E.prune(s, fav)) === JSON.stringify(fav) || E.prune(s, fav) }; }""", SCHED)
    for k in ('a', 'b'):
        ok(r[k]['complete'] and r[k]['bracket']['champion'] and sorted(r[k]['draft']) == sorted(S.TEAMS) and r[k]['draft'][31] == r[k]['bracket']['champion'], f'filled season {k}: champion picks last')
    ok(r['same'] and r['kept'], 'simulate is repeatable and keeps picks')
    ok(r['none']['left'] == r['open'] and (r['open'] == 0 or not r['none']['bracket']['champion']), 'no picks: nothing decided')
    ok(r['junk'] == {'reg': {}, 'post': {}}, 'junk picks dropped')
    ok(r['pruned'] is True, 'valid picks survive a prune')

    # draft order with traded picks
    r = js("""([rows, s]) => { const E = SeasonEngine, base = E.project(s, {}).draft;
      const rev = base.slice().reverse();
      return { base, same: E.applyDraftOrder(rows, base, base), rev: E.applyDraftOrder(rows, base, rev), revOrder: rev }; }""", [ORDER, SCHED])
    key = lambda rows: sorted((x['round'], x['team'], x['original_team']) for x in rows)
    ok(key(r['same']) == key(ORDER) and key(r['rev']) == key(ORDER), 'every real pick is still there, same owners')
    ok([x['pick'] for x in r['rev']] == [x['pick'] for x in ORDER], 'pick numbers 1..N unchanged')
    first = [x for x in r['rev'] if x['round'] == 1]
    own = [(i, x) for i, x in enumerate(first) if r['revOrder'][i] == x['original_team']]
    ok(len(own) >= 28, f'round 1 follows the new order ({len(own)} of 32 slots show their first owner)')

    # odds: against the Python file when nothing is picked
    o = js("s => { const t = performance.now(), o = SeasonEngine.odds(s, { reg: {}, post: {} }, 2000, 3); return { o, ms: performance.now() - t }; }", SCHED)
    py = json.load(open(os.path.join(DATA, 'review', f"odds_{index['season']}.json"), encoding='utf-8'))
    gap = max(abs(o['o'][t['team']][k] - t[k]) for t in py['teams'] for k in ('playoffs', 'bye', 'division', 'sb'))
    ok(gap < 0.06, f'browser odds within 6 points of Python (largest gap {gap * 100:.1f}); 2,000 seasons in {o["ms"]:.0f} ms')
    browser.close()
print(f'{len(fails)} failed')
sys.exit(bool(fails))
