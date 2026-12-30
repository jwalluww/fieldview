// NFL season engine for the browser: tiebreakers, seeds, playoff bracket, draft order, what-if odds.
// A port of nfl/scripts/simulate_season.py (same steps, same order); nfl/tests/check_season_engine.py
// proves both give identical answers. Pure functions, no DOM. Global: SeasonEngine.
(function (root) {
  'use strict';
  const DIVISIONS = {
    'AFC East': 'BUF MIA NE NYJ', 'AFC North': 'BAL CIN CLE PIT', 'AFC South': 'HOU IND JAX TEN', 'AFC West': 'DEN KC LAC LV',
    'NFC East': 'DAL NYG PHI WAS', 'NFC North': 'CHI DET GB MIN', 'NFC South': 'ATL CAR NO TB', 'NFC West': 'ARZ LAR SEA SF',
  };
  const TEAMS = Object.values(DIVISIONS).flatMap(d => d.split(' '));
  const IX = new Map(TEAMS.map((t, i) => [t, i]));
  const N = TEAMS.length;
  const DIV = TEAMS.map((_, i) => Math.floor(i / 4));
  const CONF = DIV.map(d => Math.floor(d / 4));
  const EPS = 1e-9;
  const range = (a, b) => Array.from({ length: b - a }, (_, i) => a + i);
  const IN_DIV = range(0, 8).map(d => range(0, N).filter(t => DIV[t] === d));
  const IN_CONF = [0, 1].map(c => range(0, N).filter(t => CONF[t] === c));

  // games: [{home, away, margin}] decided games only (margin = home - away, 0 = tie).
  // coin: last-resort order, one number per team (default: fixed by team, so the same picks always give the same answer).
  function table(games, coin) {
    const win = new Float64Array(N * N), cnt = new Float64Array(N * N);
    const net = new Float64Array(N), w = new Float64Array(N), n = new Float64Array(N), wlt = TEAMS.map(() => [0, 0, 0]);
    for (const g of games) {
      const h = IX.get(g.home), a = IX.get(g.away), m = g.margin, v = m === 0 ? 0.5 : m > 0 ? 1 : 0;
      cnt[h * N + a]++; cnt[a * N + h]++; n[h]++; n[a]++;
      win[h * N + a] += v; win[a * N + h] += 1 - v; w[h] += v; w[a] += 1 - v;
      net[h] += m; net[a] -= m;
      wlt[h][m === 0 ? 2 : m > 0 ? 0 : 1]++; wlt[a][m === 0 ? 2 : m > 0 ? 1 : 0]++;
    }
    const pct = new Float64Array(N), sos = new Float64Array(N), sov = new Float64Array(N);
    for (let t = 0; t < N; t++) pct[t] = w[t] / Math.max(n[t], 1);
    for (let t = 0; t < N; t++) {
      let s = 0, v = 0;
      for (let o = 0; o < N; o++) { s += cnt[t * N + o] * pct[o]; v += win[t * N + o] * pct[o]; }
      sos[t] = s / Math.max(n[t], 1); sov[t] = v / Math.max(w[t], EPS);
    }
    return { win, cnt, net, pct, sos, sov, wlt, coin: coin || TEAMS.map((_, i) => ((i * 13 + 7) % 32) / 32), coinUsed: false };
  }
  function vs(tb, t, opps) {
    let c = 0, w = 0;
    for (const o of opps) { c += tb.cnt[t * N + o]; w += tb.win[t * N + o]; }
    return c ? w / c : 0;
  }
  const h2hDivision = (tb, g) => g.map(t => vs(tb, t, g.filter(o => o !== t)));
  function h2hWildcard(tb, g) { // three or more clubs: only a clean sweep counts
    if (g.length === 2) return tb.cnt[g[0] * N + g[1]] ? h2hDivision(tb, g) : null;
    return g.map(t => {
      const rest = g.filter(o => o !== t), metAll = rest.every(o => tb.cnt[t * N + o]), v = vs(tb, t, rest);
      return metAll && v === 1 ? 1 : metAll && v === 0 ? -1 : 0;
    });
  }
  function common(tb, g, minimum) {
    const opp = range(0, N).filter(o => g.every(t => tb.cnt[t * N + o] > 0));
    if (!opp.length || g.some(t => opp.reduce((s, o) => s + tb.cnt[t * N + o], 0) < minimum)) return null;
    return g.map(t => vs(tb, t, opp));
  }
  const conf = (tb, g) => g.map(t => vs(tb, t, IN_CONF[CONF[t]]));
  const TAIL = [
    (tb, g) => g.map(t => tb.sov[t]), (tb, g) => g.map(t => tb.sos[t]), (tb, g) => g.map(t => tb.net[t]),
    (tb, g) => { tb.coinUsed = true; return g.map(t => tb.coin[t]); },
  ];
  const DIVISION_STEPS = [h2hDivision, (tb, g) => g.map(t => vs(tb, t, IN_DIV[DIV[t]])), (tb, g) => common(tb, g, 1), conf, ...TAIL];
  const WILDCARD_STEPS = [h2hWildcard, conf, (tb, g) => common(tb, g, 4), ...TAIL];

  function bestOf(tb, group, steps) { // steps restart whenever a club drops out
    let g = group.slice();
    while (g.length > 1) {
      const before = g.length;
      for (const step of steps) {
        const v = step(tb, g);
        if (!v) continue;
        const top = Math.max(...v), keep = g.filter((_, i) => v[i] > top - EPS);
        if (keep.length < g.length) { g = keep; break; }
      }
      if (g.length === before) break;
    }
    return g[0];
  }
  function rankDivision(tb, teams) {
    const left = teams.slice(), out = [];
    while (left.length) {
      const top = Math.max(...left.map(t => tb.pct[t]));
      const best = bestOf(tb, left.filter(t => tb.pct[t] > top - EPS), DIVISION_STEPS);
      out.push(best); left.splice(left.indexOf(best), 1);
    }
    return out;
  }
  function rankConference(tb, teams, divOrder) { // only the best remaining club of each division enters a tie
    const left = teams.slice(), out = [];
    while (left.length) {
      const top = Math.max(...left.map(t => tb.pct[t])), first = new Map();
      left.filter(t => tb.pct[t] > top - EPS).sort((a, b) => divOrder.indexOf(a) - divOrder.indexOf(b))
        .forEach(t => { if (!first.has(DIV[t])) first.set(DIV[t], t); });
      const best = bestOf(tb, [...first.values()], WILDCARD_STEPS);
      out.push(best); left.splice(left.indexOf(best), 1);
    }
    return out;
  }
  function seedIdx(tb) {
    return [0, 1].map(c => {
      const divs = range(4 * c, 4 * c + 4).map(d => rankDivision(tb, IN_DIV[d])), order = divs.flat();
      return rankConference(tb, divs.map(d => d[0]), order).concat(rankConference(tb, divs.flatMap(d => d.slice(1)), order));
    });
  }

  // decide(hiTeam, loTeam, round, neutral) -> winning team code, or null when it is not known yet.
  // Returns rounds[0..3] = WC, DIV, CON, SB: [{conf, hi, lo, hiSeed, loSeed, winner}]; unknown clubs are null.
  const ROUNDS = ['WC', 'DIV', 'CON', 'SB'];
  function bracket(seeds, decide) {
    const rounds = [[], [], [], []], champs = [null, null];
    const names = ['AFC', 'NFC'];
    names.forEach((name, c) => {
      const s = seeds[name], play = (r, hi, lo) => {
        const known = hi != null && lo != null;
        let winner = known ? decide(s[hi], s[lo], ROUNDS[r], false) : null;
        if (winner !== s[hi] && winner !== s[lo]) winner = null;
        rounds[r].push({ conf: name, hi: hi == null ? null : s[hi], lo: lo == null ? null : s[lo], hiSeed: hi == null ? null : hi + 1, loSeed: lo == null ? null : lo + 1, winner });
        return winner == null ? null : winner === s[hi] ? hi : lo;
      };
      // the field is reseeded every round: the best remaining seed hosts the worst
      const wc = [[1, 6], [2, 5], [3, 4]].map(([a, b]) => play(0, a, b));
      let div = [null, null];
      if (wc.every(x => x != null)) {
        const a = [0, ...wc].sort((x, y) => x - y);
        div = [play(1, a[0], a[3]), play(1, a[1], a[2])];
      } else { play(1, 0, null); play(1, null, null); }
      const b = div.every(x => x != null) ? div.slice().sort((x, y) => x - y) : [null, null];
      const ch = play(2, b[0], b[1]);
      champs[c] = ch == null ? null : s[ch];
    });
    let champion = null;
    if (champs[0] && champs[1]) {
      champion = decide(champs[0], champs[1], 'SB', true);
      if (champion !== champs[0] && champion !== champs[1]) champion = null;
    }
    rounds[3].push({ conf: null, hi: champs[0], lo: champs[1], hiSeed: null, loSeed: null, winner: champion });
    return { rounds, champion };
  }

  // Clubs in draft order by their own record. Playoff clubs move back only as far as the bracket is decided.
  function draftOrder(tb, seeds, br) {
    const cmp = (x, y) => { const a = IX.get(x), b = IX.get(y); return tb.pct[a] - tb.pct[b] > EPS ? 1 : tb.pct[b] - tb.pct[a] > EPS ? -1
      : tb.sos[a] - tb.sos[b] > EPS ? 1 : tb.sos[b] - tb.sos[a] > EPS ? -1 : tb.coin[a] - tb.coin[b]; };
    const inn = new Set([...seeds.AFC.slice(0, 7), ...seeds.NFC.slice(0, 7)]);
    const out = TEAMS.filter(t => !inn.has(t)).sort(cmp), alive = new Set(inn);
    for (const round of br.rounds.slice(0, 3)) {
      const lost = round.filter(g => g.winner).map(g => (g.winner === g.hi ? g.lo : g.hi)).sort(cmp);
      lost.forEach(t => { alive.delete(t); out.push(t); });
    }
    const sb = br.rounds[3][0];
    if (sb.winner) return out.concat(sb.winner === sb.hi ? sb.lo : sb.hi, sb.winner);
    return out.concat([...alive].sort(cmp));
  }

  // Puts the real picks (draft_order.json rows, with trades) into a new club order.
  // baseOrder = draftOrder() of the real results so far: it says whose slot each stored row is.
  // The first 32 rows of a round move with the original club; compensatory rows (the rest) stay last.
  function applyDraftOrder(rows, baseOrder, newOrder) {
    const was = new Map(baseOrder.map((t, i) => [t, i])), now = new Map(newOrder.map((t, i) => [t, i]));
    const out = [];
    for (const round of [...new Set(rows.map(r => r.round))].sort((a, b) => a - b)) {
      const all = rows.filter(r => r.round === round).sort((a, b) => a.pick - b.pick);
      const main = all.slice(0, 32), slotOf = new Map();
      // the source does not always know a traded pick's first owner: such a row shows its holder, so that
      // club appears twice and another is missing. Pair the leftovers in order.
      const by = new Map();
      main.forEach((r, i) => { const t = r.original_team || r.team; if (!by.has(t)) by.set(t, []); by.get(t).push(i); });
      const spare = [];
      by.forEach((list, t) => {
        list.sort((x, y) => Math.abs(x - was.get(t)) - Math.abs(y - was.get(t)));
        slotOf.set(list[0], t); spare.push(...list.slice(1));
      });
      const missing = baseOrder.filter(t => !by.has(t));
      spare.sort((x, y) => x - y).forEach((i, k) => slotOf.set(i, missing[k]));
      const first = all[0].pick;
      main.map((r, i) => ({ r, k: now.get(slotOf.get(i)) })).sort((x, y) => x.k - y.k).map(x => x.r).concat(all.slice(32))
        .forEach((r, i) => out.push({ pick: first + i, round, team: r.team, original_team: r.original_team }));
    }
    return out;
  }

  // ---------- picks ----------
  // sched = schedule_<season>.json. picks = { reg: {gameKey: team code or 'TIE'}, post: {'WC:BUF-NE' (teams sorted): team code} }
  const gameKey = g => `${g.week}:${g.away}@${g.home}`;
  const postKey = (round, a, b) => `${round}:${[a, b].sort().join('-')}`;
  const played = g => typeof g.home_score === 'number';

  function decided(sched, reg) {
    const out = [];
    for (const g of sched.games) {
      if (g.type !== 'REG') continue;
      if (played(g)) { out.push({ home: g.home, away: g.away, margin: g.home_score - g.away_score }); continue; }
      const p = reg[gameKey(g)];
      if (p !== g.home && p !== g.away && p !== 'TIE') continue;
      const size = Math.max(3, Math.round(Math.abs(g.margin || 0)));   // only the deepest tiebreak looks at points
      out.push({ home: g.home, away: g.away, margin: p === 'TIE' ? 0 : p === g.home ? size : -size });
    }
    return out;
  }
  function realPost(sched) {
    const m = new Map();
    sched.games.forEach(g => { if (g.type !== 'REG' && played(g)) m.set(postKey(g.type, g.home, g.away), g.home_score > g.away_score ? g.home : g.away); });
    return m;
  }
  function phi(x) { // normal cdf (Abramowitz-Stegun 7.1.26, error < 1e-7)
    const z = Math.abs(x) / Math.SQRT2, t = 1 / (1 + 0.3275911 * z);
    const e = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-z * z);
    return x >= 0 ? (1 + e) / 2 : (1 - e) / 2;
  }
  const winChance = (sched, home, away, neutral) => phi((sched.ratings[home] - sched.ratings[away] + (neutral ? 0 : sched.hfa)) / sched.sd);

  // The whole picture for a set of picks. Real playoff results win over picks once the regular season is over.
  function project(sched, picks) {
    const reg = (picks && picks.reg) || {}, post = (picks && picks.post) || {};
    const total = sched.games.filter(g => g.type === 'REG').length, games = decided(sched, reg);
    const complete = games.length === total;
    const tb = table(games), idx = seedIdx(tb);
    const coinUsed = tb.coinUsed;
    const seeds = { AFC: idx[0].map(i => TEAMS[i]), NFC: idx[1].map(i => TEAMS[i]) };
    const real = realPost(sched);
    const br = bracket(seeds, (hi, lo, round) => { const k = postKey(round, hi, lo); return complete ? real.get(k) || post[k] || null : null; });
    const records = {};
    TEAMS.forEach((t, i) => { records[t] = tb.wlt[i]; });
    return { complete, left: total - games.length, records, seeds, bracket: br, draft: draftOrder(tb, seeds, br), coinUsed };
  }

  // Seeded generator, so a shared link or a re-render gives the same "simulate the rest".
  function rng(seed) {
    let a = seed >>> 0;
    return () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  }
  // Fills every undecided game and round. how: 'favorites' or a random() function. Existing picks are kept.
  function fill(sched, picks, how) {
    const reg = Object.assign({}, picks.reg), post = Object.assign({}, picks.post);
    const choose = (home, away, p) => (how === 'favorites' ? p >= 0.5 : how() < p) ? home : away;
    for (const g of sched.games) {
      if (g.type === 'REG' && !played(g) && !reg[gameKey(g)]) reg[gameKey(g)] = choose(g.home, g.away, g.home_win);
    }
    for (let r = 0; r < 4; r++) {
      const round = project(sched, { reg, post }).bracket.rounds[r];
      round.forEach(g => { if (g.hi && g.lo && !g.winner) post[postKey(ROUNDS[r], g.hi, g.lo)] = choose(g.hi, g.lo, winChance(sched, g.hi, g.lo, r === 3)); });
    }
    return { reg, post };
  }
  // Drops picks that no longer apply (game played, or a playoff matchup that no longer exists).
  function prune(sched, picks) {
    const open = new Map(sched.games.filter(g => g.type === 'REG' && !played(g)).map(g => [gameKey(g), g]));
    const reg = {}, post = {};
    Object.keys(picks.reg || {}).forEach(k => { const g = open.get(k), p = picks.reg[k]; if (g && (p === g.home || p === g.away || p === 'TIE')) reg[k] = p; });
    const real = realPost(sched);
    for (let r = 0; r < 4; r++) {
      project(sched, { reg, post }).bracket.rounds[r].forEach(g => {
        if (!g.hi || !g.lo) return;
        const k = postKey(ROUNDS[r], g.hi, g.lo), p = (picks.post || {})[k];
        if (!real.has(k) && (p === g.hi || p === g.lo)) post[k] = p;
      });
    }
    return { reg, post };
  }
  // Odds given the picks so far: the undecided rest is simulated n times.
  function odds(sched, picks, n, seed) {
    const random = rng(seed || 1), out = {};
    TEAMS.forEach(t => { out[t] = { playoffs: 0, bye: 0, division: 0, sb: 0, pick1: 0 }; });
    const base = decided(sched, picks.reg || {}), real = realPost(sched);
    const open = sched.games.filter(g => g.type === 'REG' && !played(g) && !(picks.reg || {})[gameKey(g)]);
    for (let s = 0; s < n; s++) {
      const games = base.concat(open.map(g => {
        const size = 1 + Math.floor(random() * 14);
        return { home: g.home, away: g.away, margin: random() < g.home_win ? size : -size };
      }));
      const tb = table(games, TEAMS.map(random)), idx = seedIdx(tb);
      const seeds = { AFC: idx[0].map(i => TEAMS[i]), NFC: idx[1].map(i => TEAMS[i]) };
      const br = bracket(seeds, (hi, lo, round, neutral) => {
        const k = postKey(round, hi, lo);
        return (!open.length && real.get(k)) || (picks.post || {})[k] || (random() < winChance(sched, hi, lo, neutral) ? hi : lo);
      });
      ['AFC', 'NFC'].forEach(c => seeds[c].forEach((t, i) => { if (i < 7) out[t].playoffs++; if (i < 4) out[t].division++; if (!i) out[t].bye++; }));
      out[br.champion].sb++;
      out[draftOrder(tb, seeds, br)[0]].pick1++;
    }
    TEAMS.forEach(t => Object.keys(out[t]).forEach(k => { out[t][k] /= n; }));
    return out;
  }

  const api = { DIVISIONS, TEAMS, ROUNDS, table, seedIdx, bracket, draftOrder, applyDraftOrder, gameKey, postKey, played, winChance, project, fill, prune, odds, rng };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.SeasonEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
