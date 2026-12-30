"""NFL season simulator: playoff / seed / Super Bowl odds and projected draft order.

Source: nflverse games.csv (one request: schedule, results, betting lines since 1999).
Output: nfl/data/review/odds_<season>.json (read by nfl/review.html, Season view) and
        nfl/data/review/schedule_<season>.json (every game with its score or win chance;
        read by the Playoff Picker, whose engine is nfl/season-engine.js).

Model
  margin(home - away) = rating[home] - rating[away] + HFA + noise
  Ratings: recency-weighted ridge regression on this season's margins, shrunk toward
  CARRY x last season's final rating. Every simulated season draws its own ratings from
  their posterior, so "we are not sure how good this team is" is part of the odds.
  Games in the next unplayed week use the posted spread instead when there is one.
  Once the playoffs start, finished playoff games are fixed too (odds run to the Super Bowl).
Seeding uses the NFL tiebreakers (see rank_group); the points-ranking and touchdown
steps are replaced by net points, then a coin toss.

Any failed fetch or check prints GUARD: and keeps the old file (exit 0).
"""
import argparse
import csv
import io
import json
import os
import sys
from datetime import datetime, timezone

import numpy as np

URL = 'https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv'
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'review')
CODES = {'ARI': 'ARZ', 'LA': 'LAR', 'OAK': 'LV', 'SD': 'LAC', 'STL': 'LAR'}
DIVISIONS = {
    'AFC East': 'BUF MIA NE NYJ', 'AFC North': 'BAL CIN CLE PIT',
    'AFC South': 'HOU IND JAX TEN', 'AFC West': 'DEN KC LAC LV',
    'NFC East': 'DAL NYG PHI WAS', 'NFC North': 'CHI DET GB MIN',
    'NFC South': 'ATL CAR NO TB', 'NFC West': 'ARZ LAR SEA SF'}

# Tuned on 2010-2019, checked on 2020-2025.
RIDGE = 6.0          # games' worth of pull toward the prior
HALF_LIFE = 16.0     # weeks until a result counts half
CARRY = 0.6          # share of last season's rating kept
HFA = 1.8            # home field, points
NOISE_SD = 12.5      # single-game sd around the true rating gap (rating error comes on top)
LINE_SD = 12.7       # sd of (actual margin - posted spread)
TIE_KEEP = 0.10      # share of simulated zero margins that stay ties (~0.3% of games)
HISTORY = 5          # seasons of history used to build the prior
SIMS = 10000

TEAMS = [t for d in DIVISIONS.values() for t in d.split()]
IX = {t: i for i, t in enumerate(TEAMS)}
N = len(TEAMS)
DIV = np.array([k for k, d in enumerate(DIVISIONS.values()) for _ in d.split()])
CONF = DIV // 4


def load_games(text):
    games = []
    for r in csv.DictReader(io.StringIO(text)):
        num = lambda k: float(r[k]) if r.get(k) not in (None, '', 'NA') else None
        h, a = (CODES.get(r[k], r[k]) for k in ('home_team', 'away_team'))
        games.append(dict(season=int(r['season']), type=r['game_type'], week=int(r['week']),
                          date=r['gameday'], time=r.get('gametime') or None, h=IX[h], a=IX[a],
                          neutral=r['location'] != 'Home', hs=num('home_score'), as_=num('away_score'),
                          margin=num('result'), line=num('spread_line')))
    return games


def fit(games, prior, week):
    """Ratings (points vs average) and their covariance, from results before `week`."""
    A, b = RIDGE * np.eye(N), RIDGE * prior
    for g in games:
        w = 0.5 ** ((week - g['week']) / HALF_LIFE)
        y = g['margin'] - (0 if g['neutral'] else HFA)
        h, a = g['h'], g['a']
        A[h, h] += w; A[a, a] += w; A[h, a] -= w; A[a, h] -= w
        b[h] += w * y; b[a] -= w * y
    inv = np.linalg.inv(A)
    return inv @ b, inv


def ratings_for(all_games, season, week):
    prior = np.zeros(N)
    for s in range(season - HISTORY, season):
        reg = [g for g in all_games if g['season'] == s and g['type'] == 'REG' and g['margin'] is not None]
        if reg:
            r, _ = fit(reg, prior, 19)
            prior = CARRY * (r - r.mean())
    played = [g for g in all_games if g['season'] == season and g['type'] == 'REG'
              and g['margin'] is not None and g['week'] < week]
    return fit(played, prior, week)


# ---------- standings and tiebreakers ----------

class Table:
    """One finished (simulated) regular season."""

    def __init__(self, win, cnt, net, coin):
        self.win, self.cnt, self.net, self.coin = win, cnt, net, coin   # win[i, j] = i's wins over j (tie .5)
        self.games = cnt.sum(1)
        self.pct = win.sum(1) / np.maximum(self.games, 1)
        self.sos = (cnt @ self.pct) / np.maximum(self.games, 1)
        self.sov = (win @ self.pct) / np.maximum(win.sum(1), 1e-9)

    def vs(self, t, opp):
        c = self.cnt[t, opp].sum()
        return self.win[t, opp].sum() / c if c else 0.0

    def common(self, group, minimum):
        opp = np.flatnonzero((self.cnt[group] > 0).all(0))
        if not len(opp) or min(self.cnt[t, opp].sum() for t in group) < minimum:
            return None
        return [self.vs(t, opp) for t in group]


def h2h_division(tb, group):
    return [tb.vs(t, [o for o in group if o != t]) for t in group]


def h2h_wildcard(tb, group):
    """Two clubs: head to head. Three or more: only a clean sweep counts."""
    if len(group) == 2:
        return h2h_division(tb, group) if tb.cnt[group[0], group[1]] else None
    out = []
    for t in group:
        rest = [o for o in group if o != t]
        met_all = all(tb.cnt[t, o] for o in rest)
        v = tb.vs(t, rest)
        out.append(1 if met_all and v == 1 else -1 if met_all and v == 0 else 0)
    return out


def steps(tb, division):
    conf = lambda g: [tb.vs(t, np.flatnonzero(CONF == CONF[t])) for t in g]
    tail = [lambda g: tb.sov[g], lambda g: tb.sos[g], lambda g: tb.net[g], lambda g: tb.coin[g]]
    if division:
        div = lambda g: [tb.vs(t, np.flatnonzero(DIV == DIV[t])) for t in g]
        return [lambda g: h2h_division(tb, g), div, lambda g: tb.common(g, 1), conf] + tail
    return [lambda g: h2h_wildcard(tb, g), conf, lambda g: tb.common(g, 4)] + tail


def best_of(tb, group, division):
    """The one club that wins the tiebreak. The steps restart whenever a club drops out."""
    group = list(group)
    while len(group) > 1:
        for step in steps(tb, division):
            v = step(group)
            if v is None:
                continue
            top = max(v)
            keep = [t for t, x in zip(group, v) if x > top - 1e-9]
            if len(keep) < len(group):
                group = keep
                break
    return group[0]


def rank_division(tb, teams):
    left, out = list(teams), []
    while left:
        top = max(tb.pct[t] for t in left)
        out.append(best_of(tb, [t for t in left if tb.pct[t] > top - 1e-9], True))
        left.remove(out[-1])
    return out


def rank_conference(tb, teams, div_order):
    """Across divisions: only the best remaining club of each division may enter a tie."""
    left, out = list(teams), []
    while left:
        top = max(tb.pct[t] for t in left)
        tied = [t for t in left if tb.pct[t] > top - 1e-9]
        first = {}
        for t in sorted(tied, key=div_order.index):
            first.setdefault(DIV[t], t)
        out.append(best_of(tb, list(first.values()), False))
        left.remove(out[-1])
    return out


def seed(tb, spots=7):
    """[AFC, NFC] -> all 16 clubs in order: division winners, wild cards, the rest."""
    out = []
    for c in (0, 1):
        divs = [rank_division(tb, np.flatnonzero(DIV == d)) for d in range(4 * c, 4 * c + 4)]
        order = [t for d in divs for t in d]
        winners = rank_conference(tb, [d[0] for d in divs], order)
        out.append(winners + rank_conference(tb, [t for d in divs for t in d[1:]], order))
    return out


# ---------- simulation ----------

def play_in(seeds, game, spots):
    """One conference bracket (reseeded each round). -> champion, losers by round."""
    byes = 1 if spots == 7 else 2
    alive, lost = list(range(spots)), []
    first = True
    while len(alive) > 1:
        rest, field = (alive[:byes], alive[byes:]) if first else ([], alive)
        first = False
        winners, out = [], []
        for k in range(len(field) // 2):
            hi, lo = field[k], field[-1 - k]
            w = hi if game(seeds[hi], seeds[lo], False) else lo
            winners.append(w)
            out.append(seeds[lo if w == hi else hi])
        lost.append(out)
        alive = sorted(rest + winners)
    return seeds[alive[0]], lost


def simulate(all_games, season, week, sims=SIMS, use_line=True, rng_seed=1, spots=7):
    """Odds as of the start of `week`: results before it are fixed, the rest is simulated."""
    rng = np.random.default_rng(rng_seed)
    reg = [g for g in all_games if g['season'] == season and g['type'] == 'REG']
    done = [g for g in reg if g['margin'] is not None and (week is None or g['week'] < week)]
    todo = [g for g in reg if g not in done]
    now = min((g['week'] for g in todo), default=19)
    # live runs also use results already in from the current week
    mean, inv = ratings_for(all_games, season, now + 1 if week is None else week)
    mean = mean - mean.mean()
    post = {} if week else {frozenset((g['h'], g['a'])): g['h'] if g['margin'] > 0 else g['a'] for g in all_games
                            if g['season'] == season and g['type'] != 'REG' and g['margin'] is not None}
    draw = mean + rng.standard_normal((sims, N)) @ np.linalg.cholesky(inv * NOISE_SD ** 2).T

    win0, cnt, net0 = np.zeros((N, N)), np.zeros((N, N)), np.zeros(N)
    for g in reg:
        cnt[g['h'], g['a']] += 1; cnt[g['a'], g['h']] += 1
    for g in done:
        v = 0.5 if g['margin'] == 0 else float(g['margin'] > 0)
        win0[g['h'], g['a']] += v; win0[g['a'], g['h']] += 1 - v
        net0[g['h']] += g['margin']; net0[g['a']] -= g['margin']

    margins = np.zeros((sims, len(todo)))
    for k, g in enumerate(todo):
        if use_line and g['line'] is not None and g['week'] == now:
            m = g['line'] + LINE_SD * rng.standard_normal(sims)
        else:
            m = draw[:, g['h']] - draw[:, g['a']] + (0 if g['neutral'] else HFA) + NOISE_SD * rng.standard_normal(sims)
        m = np.rint(m)
        zero = (m == 0) & (rng.random(sims) > TIE_KEEP)
        m[zero] = rng.choice([-3, 3], zero.sum())
        margins[:, k] = m

    seeds_ct = np.zeros((N, 17)); made = np.zeros((sims, N), bool)
    division, conf_t, sb, wins = np.zeros(N), np.zeros(N), np.zeros(N), np.zeros((sims, N))
    picks = np.zeros((N, N))
    coin = rng.random((sims, N))
    for s in range(sims):
        win, net = win0.copy(), net0.copy()
        for k, g in enumerate(todo):
            m = margins[s, k]
            v = 0.5 if m == 0 else float(m > 0)
            win[g['h'], g['a']] += v; win[g['a'], g['h']] += 1 - v
            net[g['h']] += m; net[g['a']] -= m
        tb = Table(win, cnt, net, coin[s])
        wins[s] = win.sum(1)
        order = seed(tb, spots)

        def game(hi, lo, neutral):
            if not todo and frozenset((hi, lo)) in post:       # already played
                return post[frozenset((hi, lo))] == hi
            d = draw[s, hi] - draw[s, lo] + (0 if neutral else HFA)
            return d + NOISE_SD * rng.standard_normal() > 0

        champs, out_rounds = [], []
        for conf in order:
            for k, t in enumerate(conf):
                seeds_ct[t, k + 1] += 1
            made[s, conf[:spots]] = True
            division[conf[:4]] += 1
            ch, lost = play_in(conf, game, spots)
            champs.append(ch); out_rounds.append(lost)
        conf_t[champs] += 1
        w = champs[0] if game(champs[0], champs[1], True) else champs[1]
        sb[w] += 1
        # draft order: misses first, then by playoff exit; inside a group worst record, then weakest schedule
        key = lambda t: (round(tb.pct[t], 6), round(tb.sos[t], 6), coin[s, t])
        order_d = sorted([t for c in order for t in c[spots:]], key=key)
        for r in range(len(out_rounds[0])):
            order_d += sorted(out_rounds[0][r] + out_rounds[1][r], key=key)
        order_d += [t for t in champs if t != w] + [w]
        picks[order_d, np.arange(N)] += 1

    # sd of one game's margin when the ratings themselves are uncertain (average pair of teams)
    pair_sd = NOISE_SD * float(np.sqrt(1 + 2 * (np.trace(inv) - inv.sum() / N) / (N - 1)))
    return dict(now=now, mean=mean, sd=pair_sd, todo=todo, margins=margins, made=made, wins=wins,
                seeds=seeds_ct / sims, playoffs=made.mean(0), division=division / sims,
                bye=seeds_ct[:, 1:(2 if spots == 7 else 3)].sum(1) / sims,
                conf=conf_t / sims, sb=sb / sims, picks=picks / sims, win0=win0, done=done, sims=sims)


# ---------- output ----------

def schedule(all_games, season, r):
    """Every game of the season: played ones with the score, the rest with the simulated win chance."""
    left = {id(g): r['margins'][:, k] for k, g in enumerate(r['todo'])}
    rows = []
    for g in all_games:
        if g['season'] != season or (g['type'] != 'REG' and g['margin'] is None):
            continue                                    # unplayed playoff games come from the bracket
        row = dict(type=g['type'], week=g['week'], date=g['date'], time=g['time'],
                   away=TEAMS[g['a']], home=TEAMS[g['h']], neutral=g['neutral'])
        if g['margin'] is not None:
            row.update(away_score=int(g['as_']), home_score=int(g['hs']))
        else:
            m = left[id(g)]
            row.update(home_win=round(float((m > 0).sum() / max((m != 0).sum(), 1)), 3), margin=round(float(m.mean()), 1))
        rows.append(row)
    return dict(season=season, hfa=HFA, sd=round(r['sd'], 2),
                ratings={TEAMS[t]: round(float(r['mean'][t]), 1) for t in range(N)}, games=rows)


def write_if_changed(path, obj):
    old = json.load(open(path, encoding='utf-8')) if os.path.exists(path) else {}
    if {k: v for k, v in old.items() if k != 'fetched_at'} == obj:
        return False
    obj = dict(obj, fetched_at=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    return True


def build(all_games, season, sims, r=None):
    r = r or simulate(all_games, season, None, sims)
    rd = lambda x: round(float(x), 4)
    wl = np.zeros((N, 3), int)
    for g in r['done']:
        i = 2 if g['margin'] == 0 else 0 if g['margin'] > 0 else 1
        wl[g['h'], i] += 1; wl[g['a'], [1, 0, 2][i]] += 1
    nxt = {}
    games = []
    for k, g in enumerate(r['todo']):
        m = r['margins'][:, k]
        games.append(dict(week=g['week'], date=g['date'], home=TEAMS[g['h']], away=TEAMS[g['a']], neutral=g['neutral'],
                          home_win=rd((m > 0).mean()), tie=rd((m == 0).mean())))
        for t, won in ((g['h'], m > 0), (g['a'], m < 0)):
            if t not in nxt:
                cond = lambda mask: rd(r['made'][mask, t].mean()) if mask.sum() >= 100 else None
                nxt[t] = dict(week=g['week'], opp=TEAMS[g['a'] if t == g['h'] else g['h']], home=bool(t == g['h']),
                              win=rd(won.mean()), playoffs_if_win=cond(won), playoffs_if_loss=cond(~won & (m != 0)))
    teams = []
    for t in range(N):
        w = r['wins'][:, t]
        slot = r['picks'][t]
        teams.append(dict(team=TEAMS[t], record=wl[t].tolist(), rating=round(float(r['mean'][t]), 1),
                          wins_mean=round(float(w.mean()), 1), playoffs=rd(r['playoffs'][t]), division=rd(r['division'][t]),
                          bye=rd(r['bye'][t]), conf=rd(r['conf'][t]), sb=rd(r['sb'][t]),
                          seeds=[rd(x) for x in r['seeds'][t, 1:8]], next=nxt.get(t),
                          pick_mean=round(float((slot * np.arange(1, 33)).sum()), 1), pick_first=rd(slot[0]), pick_top5=rd(slot[:5].sum())))
    return dict(season=season, week=r['now'], sims=sims, games_left=len(r['todo']), teams=teams, games=games)


def check(o, prev):
    s = lambda k: sum(t[k] for t in o['teams'])
    for k, want in (('playoffs', 14), ('division', 8), ('bye', 2), ('conf', 2), ('sb', 1), ('pick_first', 1)):
        if abs(s(k) - want) > 0.05:
            return f'{k} adds up to {s(k):.3f}, expected {want}'
    if prev and prev.get('season') == o['season'] and o['games_left'] > prev.get('games_left', 999):
        return f"{o['games_left']} games left, more than the stored {prev['games_left']}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv', help='local games.csv instead of the download')
    ap.add_argument('--season', type=int)
    ap.add_argument('--sims', type=int, default=SIMS)
    ap.add_argument('--out-dir', default=OUT_DIR)
    a = ap.parse_args()
    try:
        if a.csv:
            text = open(a.csv, encoding='utf-8').read()
        else:
            import requests
            resp = requests.get(URL, timeout=60)
            resp.raise_for_status()
            text = resp.text
        games = load_games(text)
    except Exception as e:
        print(f'GUARD: games.csv not usable ({e}); keeping the old odds'); return
    # latest season with a regular-season result
    season = a.season or max(g['season'] for g in games if g['type'] == 'REG' and g['margin'] is not None)
    reg = [g for g in games if g['season'] == season and g['type'] == 'REG']
    if len(reg) not in (271, 272):
        print(f'GUARD: {len(reg)} regular-season games for {season}, expected 272; keeping the old odds'); return
    path = os.path.join(a.out_dir, f'odds_{season}.json')
    prev = json.load(open(path, encoding='utf-8')) if os.path.exists(path) else None
    r = simulate(games, season, None, a.sims)
    o = build(games, season, a.sims, r)
    bad = check(o, prev)
    if bad:
        print(f'GUARD: {bad}; keeping the old odds'); return
    print(f"{season} week {o['week']}, {o['games_left']} games left, {a.sims} sims")
    print('odds', 'written' if write_if_changed(path, o) else 'unchanged')
    sched = os.path.join(a.out_dir, f'schedule_{season}.json')
    print('schedule', 'written' if write_if_changed(sched, schedule(games, season, r)) else 'unchanged')


if __name__ == '__main__':
    main()
