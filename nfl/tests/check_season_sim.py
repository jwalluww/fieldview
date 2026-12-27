"""Checks for nfl/scripts/simulate_season.py (downloads games.csv, or pass a local path).

1. Seeding: the real wild-card pairings of every season 2002-2025 from final results.
2. Finished season: 2025 comes out as played (champion SEA) with every odds column 0 or 1.
3. Output file: totals, conditional odds and seeds are consistent.
"""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'scripts'))
import simulate_season as S

if len(sys.argv) > 1:
    text = open(sys.argv[1], encoding='utf-8').read()
else:
    import requests
    text = requests.get(S.URL, timeout=60).text
G = S.load_games(text)
fails = []


def ok(cond, label):
    print(('PASS ' if cond else 'FAIL ') + label)
    if not cond:
        fails.append(label)


for y in range(2002, 2026):
    win, cnt, net = np.zeros((32, 32)), np.zeros((32, 32)), np.zeros(32)
    for g in G:
        if g['season'] == y and g['type'] == 'REG' and g['margin'] is not None:
            h, a, m = g['h'], g['a'], g['margin']
            v = 0.5 if m == 0 else float(m > 0)
            cnt[h, a] += 1; cnt[a, h] += 1
            win[h, a] += v; win[a, h] += 1 - v
            net[h] += m; net[a] -= m
    conf = S.seed(S.Table(win, cnt, net, np.zeros(32)))
    pairs = [(1, 6), (2, 5), (3, 4)] if y >= 2020 else [(2, 5), (3, 4)]
    got = {(c[i], c[j]) for c in conf for i, j in pairs}
    want = {(g['h'], g['a']) for g in G if g['season'] == y and g['type'] == 'WC'}
    ok(got == want, f'{y} wild-card pairings')

r = S.simulate(G, 2025, None, sims=50)
ok(S.TEAMS[r['sb'].argmax()] == 'SEA' and r['sb'].max() == 1, '2025 champion is SEA')
ok(set(np.unique(r['playoffs'])) == {0, 1}, '2025 playoff odds are all 0 or 1')

season = max(g['season'] for g in G if g['type'] == 'REG' and g['margin'] is not None)
o = S.build(G, season, 2000)
ok(S.check(o, None) is None, f'{season} odds add up')
for t in o['teams']:
    if abs(sum(t['seeds']) - t['playoffs']) > 0.001 or not t['sb'] <= t['conf'] <= t['playoffs'] or t['division'] > t['playoffs'] + 1e-9:
        ok(False, f"{t['team']} odds are ordered")
    n = t['next']
    if n and None not in (n['playoffs_if_win'], n['playoffs_if_loss']):
        ok(n['playoffs_if_win'] >= n['playoffs_if_loss'] - 0.05, f"{t['team']} winning does not hurt")
print(f'{len(fails)} failed')
sys.exit(bool(fails))
