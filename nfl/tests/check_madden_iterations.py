"""Offline check of scrape_madden_ea.py's iteration ordering and edition guard. No server, no network.

Usage: fieldview_env\\Scripts\\python.exe nfl/tests/check_madden_iterations.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'scripts'))
import scrape_madden_ea as M

fails = []


def check(cond, label):
    print(('PASS ' if cond else 'FAIL ') + label)
    if not cond:
        fails.append(label)


order = ['1-base', 'madden-ratings-week-9', 'madden-ratings-week-18', '20-wild-card-round', '21-divisional-round',
         '22-conference-championship-round', '23-super-bowl']
ranks = [M.week_of(i) for i in order]
check(ranks[0] == 0, 'launch id is 0')
check(None not in ranks and ranks == sorted(set(ranks)), f'launch < week 9 < week 18 < playoff rounds < super bowl {ranks}')
check(M.week_of('10-week-9') == 9, "last season's week ids")
check(all(M.week_of(i) is None for i in ('pro-bowl', '', None)), 'unknown ids are None')


def listed(ids):
    M.ea_ratings._get_page = lambda *a, **k: {'items': [{'availableIterations': [{'id': i} for i in ids]}]}
    return M.newest_iteration()


check(listed(order + ['mystery']) == '23-super-bowl', 'newest is the super bowl; an unknown id is ignored (with a warning)')
check(listed(order[:3]) == 'madden-ratings-week-18', 'newest week')
check(listed(['1-base']) == '', 'launch only: no iteration asked for')


def cards(marked, total=100):
    teams = [name for name, _ in M.TEAMS]
    return [{'avatarUrl': M.EDITION_MARKER if i < marked else 'generic', 'iteration': {'id': 'x'},
             'team': {'label': teams[i % 32]}} for i in range(total)]


check(M.validate(cards(60)) is None, '60% marker share passes')
check(M.validate(cards(0)) is not None, "no marker (last season's cards) is rejected")
print(f'{len(fails)} failed')
sys.exit(bool(fails))
