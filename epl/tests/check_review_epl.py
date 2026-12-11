"""Playwright check for epl/review.html and PitchView's "not on the pitch" card. Real data, 1280x900 and 1920x1080.
Run from the repo root with `python -m http.server 8765` up (or pass a base URL, e.g. https://fieldviewsports.com:
the expected values come from the local data files, so they must match what is deployed).

Data: scores = goal events (own goals credit the team that benefited, penalties count), box goals + the other side's
own goals = score, records = a W-D-L tally of the stored finals as of each match, the table = a tally of every stored
final (P W D L GF GA Pts, last 5), every match's gameweek = the FPL fixture for its (home, away) pair, index matches the
gameweek files, nothing unjoined, all 20 clubs use our codes (no MAN / MNC), every formation seen has pitch coordinates.
ReView: defaults, ?view= ?gw= ?game= round trips, previous / next over every stored gameweek with the top 5s (Goals,
Assists, G+A, Shots on target, Saves) recomputed independently from the events and box scores (an own goal and a penalty
included), a simulated partial gameweek (pending + postponed tiles), the match panel for an own-goal / penalty / red-card
match (timeline, team stats, lineups on the pitch, box score with rating chips, highlights; every close path; reload),
the mini pitch of EVERY stored match (22 dots, none overlapping, all names clear of each other, everything inside the
pitch) plus the list fallback for a missing / unmapped formation, season table / scorers / assisters against the season
file, links into PitchView, no page scroll / sideways overflow, poisoned strings, missing season / gameweek / index.
PitchView: ?player= for a player not on the pitch (3 teams), every close path, switching to an on-pitch player, ignored cases.
Google Analytics requests are blocked. Screenshots go to epl/tests/screens/ (gitignored).
Usage: fieldview_env\\Scripts\\python.exe epl/tests/check_review_epl.py [base_url]
"""
import glob, json, os, re, sys, unicodedata
from datetime import datetime
from zoneinfo import ZoneInfo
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


idx = load('epl/data/review/index.json')
season = load(f'epl/data/review/season_{idx["season"] + 1}.json')
master = load('epl/data/epl_players_master.json')
fixtures = load('epl/data/review/fixtures.json')
GWS = sorted(int(k) for k in idx['gws'])
DATA = {n: load(f'epl/data/review/gw_{idx["season"]}_{n}.json') for n in GWS}
current = idx['current_gw']

NOSCROLL = ('document.documentElement.scrollHeight <= innerHeight && document.body.scrollHeight <= innerHeight'
            ' && document.documentElement.scrollWidth <= innerWidth && document.body.scrollWidth <= innerWidth')
NOHSCROLL = ('[...document.querySelectorAll("#gwPanel, #seasonBody, #gameDetail, .gd-body")]'
             '.every(e => e.scrollWidth <= e.clientWidth + 1)')
GD_OPEN = 'document.body.classList.contains("game-open")'
GW_BTN, SEASON_BTN = '#viewSeg [data-view="gameweek"]', '#viewSeg [data-view="season"]'
VISIBLE = ('() => Object.fromEntries(["gwPanel", "seasonPanel", "gwNav", "caption"].map(id => '
           '[id, document.getElementById(id).getClientRects().length > 0]))')
GW_ONLY = {'gwPanel': True, 'seasonPanel': False, 'gwNav': True, 'caption': True}
COMBO = """() => Object.fromEntries([...document.querySelectorAll('.combo .card')].map(c => [c.dataset.cat,
    [...c.querySelectorAll('.row')].map(r => [r.querySelector('.nm').textContent, +r.querySelector('.val').textContent])]))"""
# every box table as shown: [side, [[group, name, chip, href, [cells]]]]
BOXES = """() => [...document.querySelectorAll('.box:not(.subs) .card')].map(c => { const rows = []; let group = null;
    for (const tr of [...c.querySelectorAll('tr')].slice(1)) {
      if (tr.classList.contains('grp')) { group = tr.textContent; continue; }
      rows.push([group, tr.querySelector('.nm').textContent, tr.querySelector('.ovr').textContent,
        (tr.querySelector('a.plink') || { getAttribute: () => null }).getAttribute('href'),
        [...tr.querySelectorAll('td')].slice(1).map(e => e.textContent)]); }
    return [c.dataset.side, rows]; })"""
# every game's mini pitch, measured in the browser: rectangles of dots, name pills and substitution pills
MEASURE_ALL = """async () => {
  const rect = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const out = [];
  for (const gw of GWS) {
    await showGw(gw);
    for (const g of gwCache[gw].games) {
      openDetail(g.id);
      const pitch = document.getElementById('lpPitch');
      if (!pitch) { out.push({ gw, id: g.id, fallback: !!document.getElementById('lpFallback') }); continue; }
      out.push({ gw, id: g.id, pitch: rect(pitch), units: [...pitch.querySelectorAll('.lp')].map(e => ({
        side: e.dataset.side, place: e.dataset.place, unit: rect(e), dot: rect(e.querySelector('.lp-dot')),
        name: rect(e.querySelector('.lp-name')), off: e.querySelector('.lp-off') ? rect(e.querySelector('.lp-off')) : null })) });
    }
    closeDetail();
  }
  return out; }"""


def as_of(stamp):
    x = datetime.fromisoformat(stamp.replace('Z', '+00:00')).astimezone(ZoneInfo('America/Chicago'))
    return f'{x:%b} {x.day}, {x.year}'


def caption_for(n):
    d = DATA[n]
    left = d.get('games_remaining')
    mid = f' so far, in progress: {left} match{"" if left == 1 else "es"} left' if d.get('partial') else ''
    return f'Gameweek {n}{mid}, as of {as_of(d["fetched_at"])}'


def mp(pid):
    return master.get(str(pid)) if pid is not None else None


def href_of(pid):
    m = mp(pid)
    return f'pitch-view.html?team={m["team_short"]}&player={m["player_id"]}' if m else None


def chip_of(pid):
    m = mp(pid)
    return str(round(m['overall_rating'])) if m and m.get('overall_rating') is not None else ''


def plain(n):
    """Accent-insensitive, case-insensitive: the page's ties are alphabetical the way a reader sorts (Joao before Jordan)."""
    return ''.join(c for c in unicodedata.normalize('NFD', n) if not unicodedata.combining(c)).casefold()


def key_of(p):
    return p['id'] if p['id'] is not None else None


def expected_leaders(data):
    """Independent of the page: goals and assists from the EVENTS (own goals never count, penalties do), shots on
    target and saves from the box scores; summed per player across the gameweek's matches; ties alphabetical."""
    goals, assists, sot, saves, names = {}, {}, {}, {}, {}
    labels = data['box_labels']
    for g in data['games']:
        for e in g['events']:
            if e['type'] in ('goal', 'penalty_goal'):
                goals[e['player']['id']] = goals.get(e['player']['id'], 0) + 1
                names[e['player']['id']] = e['player']['name']
                if e['assist']:
                    assists[e['assist']['id']] = assists.get(e['assist']['id'], 0) + 1
                    names[e['assist']['id']] = e['assist']['name']
        for side in ('home', 'away'):
            for r in g['box'][side]:
                names[r['id']] = r['name']
                for table, col in ((sot, 'SOT'), (saves, 'SV')):
                    v = r['stats'][labels.index(col)] or 0
                    if v:
                        table[r['id']] = table.get(r['id'], 0) + v
    ga = {k: goals.get(k, 0) + assists.get(k, 0) for k in set(goals) | set(assists)}
    top = lambda t: [[names[k], v] for k, v in sorted(((k, v) for k, v in t.items() if v > 0), key=lambda kv: (-kv[1], plain(names[kv[0]])))[:5]]
    return {'g': top(goals), 'a': top(assists), 'ga': top(ga), 'sot': top(sot), 'sv': top(saves)}


# ------------------------------------------------------------ data
games = [g for n in GWS for g in DATA[n]['games']]
by_pair = {(f['home'], f['away']): f for f in fixtures['fixtures']}
codes = set(fixtures['teams'].values())
check(len(games) == sum(v['final'] for v in idx['gws'].values()) and len(codes) == 20, f'data: {len(games)} stored matches, 20 clubs')
check(all(g[s]['team'] in codes for g in games for s in ('home', 'away')) and 'MAN' not in {g[s]['team'] for g in games for s in ('home', 'away')},
      'data: every team code is one of our 20 (ESPN MAN -> MUN, MNC -> MCI)')
check(len({g[s]['team'] for g in games for s in ('home', 'away')}) == 20, 'data: all 20 clubs appear')
join_bad = [g['id'] for n in GWS for g in DATA[n]['games'] if by_pair[(g['home']['team'], g['away']['team'])]['event'] != n or g['gw'] != n]
check(not join_bad, f'data: every match sits in its FPL gameweek {join_bad[:4]}')
check(idx['unjoined'] == [] and len({g['id'] for g in games}) == len(games), f'data: nothing unjoined, no duplicate match ({len(idx["unjoined"])})')
check(all(idx['gws'][str(n)] == {'final': len(DATA[n]['games']), 'pending': len(DATA[n].get('pending', [])), 'postponed': len(DATA[n].get('postponed', [])),
                                 'first': min(g['kickoff'] for g in DATA[n]['games']), 'last': max(g['kickoff'] for g in DATA[n]['games'])} for n in GWS),
      f'data: index matches {len(GWS)} gameweek files')
check(sorted(int(re.search(r'_(\d+)\.json', f).group(1)) for f in glob.glob(f'epl/data/review/gw_{idx["season"]}_*.json')) == GWS, 'data: no unindexed gameweek file')
bad, og_n, pen_n, red_n = [], 0, 0, 0
for g in games:
    for side, other in (('home', 'away'), ('away', 'home')):
        t = g[side]
        goals = sum(1 for e in g['events'] if e['team'] == t['team'] and e['type'] in ('goal', 'penalty_goal', 'own_goal'))
        box = sum(r['stats'][0] or 0 for r in g['box'][side]) + sum(r['stats'][DATA[GWS[0]]['box_labels'].index('OG')] or 0 for r in g['box'][other])  # OG column
        if goals != t['score'] or box != t['score']:
            bad.append((g['id'], side, goals, box, t['score']))
    for e in g['events']:
        og_n += e['type'] == 'own_goal'
        pen_n += e['type'] == 'penalty_goal'
        red_n += e['type'] in ('red', 'second_yellow')
check(not bad, f'data: goal events and box goals (+ the other side\'s own goals) equal every score {bad[:4]}')
check(og_n > 0 and pen_n > 0 and red_n > 0, f'data: {og_n} own goals, {pen_n} penalties, {red_n} red cards in the backfill')
check(all(e['player']['id'] and e['minute'] for g in games for e in g['events']), 'data: every event has a player and a minute')
# records: ESPN's record on each match = our W-D-L tally through that match (as of the match, like the NHL's)
tally, rec_bad = {}, []
for g in sorted(games, key=lambda x: (x['kickoff'], x['id'])):
    for side, other in (('home', 'away'), ('away', 'home')):
        t = g[side]
        w, d, l = tally.get(t['team'], (0, 0, 0))
        a, b_ = t['score'], g[other]['score']
        w, d, l = (w + 1, d, l) if a > b_ else (w, d + 1, l) if a == b_ else (w, d, l + 1)
        tally[t['team']] = (w, d, l)
        if t['record'] != f'{w}-{d}-{l}':
            rec_bad.append((g['id'], t['team'], t['record'], f'{w}-{d}-{l}'))
check(not rec_bad, f'data: stored records equal a W-D-L tally through each match ({len(games) * 2} team records) {rec_bad[:4]}')
# table = a tally of the stored finals
tab = {}
for g in games:
    for side, other in (('home', 'away'), ('away', 'home')):
        t = tab.setdefault(g[side]['team'], dict(p=0, w=0, d=0, l=0, gf=0, ga=0, seq=[]))
        a, b_ = g[side]['score'], g[other]['score']
        t['p'] += 1; t['gf'] += a; t['ga'] += b_
        t['w'] += a > b_; t['d'] += a == b_; t['l'] += a < b_
        t['seq'].append((g['kickoff'], 'W' if a > b_ else 'D' if a == b_ else 'L'))
off = []
for r in season['standings']:
    t = tab[r['team']]
    want = (t['p'], t['w'], t['d'], t['l'], t['gf'], t['ga'], 3 * t['w'] + t['d'] - r['deducted'], ''.join(x for _, x in sorted(t['seq'])[-5:]))
    if (r['played'], r['wins'], r['draws'], r['losses'], r['gf'], r['ga'], r['points'], r['form']) != want or r['gd'] != r['gf'] - r['ga']:
        off.append((r['team'], want))
check(len(season['standings']) == 20 and not off, f'data: table P W D L GF GA Pts and last 5 equal a tally of the stored finals {off[:3]}')
check([r['rank'] for r in season['standings']] == list(range(1, 21)) and
      all(r['band'] == {'Champions League': 'ucl', 'Europa League': 'uel', 'Conference League': 'uecl', 'Relegation': 'rel'}.get(r['note']) for r in season['standings']),
      'data: ranks 1..20, band = ESPN note')
formations = {l['formation'] for g in games for l in g['lineups'].values()}
check(all(len(l['starters']) == 11 and sorted(s['place'] for s in l['starters']) == list(range(1, 12)) for g in games for l in g['lineups'].values()),
      'data: every lineup has 11 starters in places 1..11')
mapped = sum(1 for g in games for l in g['lineups'].values() for s in l['starters'] + l['subs'] if s['player_id'] is not None)
total = sum(1 for g in games for l in g['lineups'].values() for s in l['starters'] + l['subs'])
print(f'     lineup rows mapped to player_id: {mapped}/{total} ({100 * mapped / total:.1f}%); formations seen: {sorted(formations)}')
# same-surname teammates never share a player_id
clash = {}
for g in games:
    for side in ('home', 'away'):
        for s in g['lineups'][side]['starters'] + g['lineups'][side]['subs']:
            if s['player_id'] is not None:
                clash.setdefault(s['player_id'], set()).add(s['id'])
check(all(len(v) == 1 for v in clash.values()), 'data: no player_id belongs to two ESPN players')
og_game = next(g for g in reversed(games) if any(e['type'] == 'own_goal' for e in g['events']) and any(e['type'] == 'penalty_goal' for e in g['events'])
               or any(e['type'] == 'own_goal' for e in g['events']))
red_game = next(g for g in reversed(games) if any(e['type'] in ('red', 'second_yellow') for e in g['events']))
pen_game = next(g for g in reversed(games) if any(e['type'] == 'penalty_goal' for e in g['events']))
gw_of = lambda g: g['gw']
hl_game = next(g for g in reversed(games) if g['highlights'])

with sync_playwright() as pw:
    b = pw.chromium.launch()

    def new_page(w=1280, h=900):
        ctx = b.new_context(viewport={'width': w, 'height': h}, timezone_id='America/Chicago')
        ctx.route(re.compile(r'googletagmanager|google-analytics'), lambda r: r.abort())
        page = ctx.new_page()
        errs = []
        page.on('pageerror', lambda e: errs.append(str(e)))
        return page, errs

    for (w, h) in [(1280, 900), (1920, 1080)]:
        page, errs = new_page(w, h)
        shot = lambda name: page.screenshot(path=os.path.join(SHOTS, f'review_{name}_{w}.png'))

        def go(query='', wait='.tile'):
            page.goto(BASE + '/epl/review.html' + query)
            page.wait_for_selector(wait)
            page.wait_for_load_state('networkidle')

        def query():
            return page.url.split('?')[1] if '?' in page.url else ''

        def on_gw(n):
            page.wait_for_function('c => document.getElementById("caption").textContent === c', arg=caption_for(n))

        # defaults
        go()
        data = DATA[current]
        check(page.evaluate(VISIBLE) == GW_ONLY, f'{w}: default view is Gameweek only')
        check(query() == f'view=gameweek&gw={current}' and page.input_value('#gwSelect') == str(current), f'{w}: default gameweek is current_gw ({query()})')
        check(page.inner_text('#caption') == caption_for(current), f'{w}: caption "{page.inner_text("#caption")}"')
        opts = page.locator('#gwSelect option').all_inner_texts()
        check(opts == [f'Gameweek {n}' + (f' (in progress: {idx["gws"][str(n)]["pending"]} left)' if idx['gws'][str(n)]['pending'] else '') for n in GWS], f'{w}: {len(opts)} select options')
        n_tiles = len(data['games']) + len(data.get('pending', [])) + len(data.get('postponed', []))
        check(page.locator('.tile').count() == n_tiles and page.locator('.tile .t-row.win').count() == sum(1 for g in data['games'] if g['home']['winner'] or g['away']['winner']),
              f'{w}: {n_tiles} tiles, one bold winner per decided final')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: gameweek view, no page scroll / sideways overflow')
        shot('gameweek')

        # arrows visit every stored gameweek; top 5s recomputed for each
        go(f'?gw={GWS[-1]}')
        seen, wrong, scroll = [GWS[-1]], [], []
        while page.is_enabled('#prevGw'):
            page.click('#prevGw')
            n = int(page.input_value('#gwSelect'))
            on_gw(n)
            seen.append(n)
            got, exp = page.evaluate(COMBO), expected_leaders(DATA[n])
            if got != exp:
                wrong.append((n, {k: (got.get(k), exp[k]) for k in exp if got.get(k) != exp[k]}))
            if page.locator('button.tile').count() != len(DATA[n]['games']):
                wrong.append((n, 'tiles'))
            if not (page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL)):
                scroll.append(n)
        check(seen == GWS[::-1], f'{w}: previous arrow walks all {len(GWS)} stored gameweeks')
        check(not wrong, f'{w}: top 5s (Goals, Assists, G+A, Shots on target, Saves) match the events / box scores in every gameweek {wrong[:2]}')
        check(not scroll, f'{w}: no gameweek scrolls the page {scroll[:3]}')
        go(f'?gw={GWS[0]}')
        check(page.is_disabled('#prevGw') and page.is_enabled('#nextGw'), f'{w}: arrow state on the first gameweek')
        page.select_option('#gwSelect', str(GWS[len(GWS) // 2]))
        on_gw(GWS[len(GWS) // 2])
        check(query() == f'view=gameweek&gw={GWS[len(GWS) // 2]}', f'{w}: select changes the gameweek ({query()})')
        for q in ('?gw=99', '?gw=abc', '?view=bogus'):
            go(q)
            check(query() == f'view=gameweek&gw={current}', f'{w}: "{q}" falls back to the defaults')
        # the own goal is not a goal for its scorer, the penalty is (top 5s were checked above): spot-check the pair
        og = next(e for e in og_game['events'] if e['type'] == 'own_goal')
        go(f'?gw={gw_of(og_game)}')
        goals_card = page.evaluate(COMBO)['g']
        exp_goals = expected_leaders(DATA[gw_of(og_game)])['g']
        check(goals_card == exp_goals, f'{w}: own goal ({og["player"]["name"]}) is not in the Goals top 5')

        # match panel: a game with an own goal / a red card / a penalty
        for label, game in (('own goal', og_game), ('red card', red_game), ('penalty', pen_game)):
            n = gw_of(game)
            go(f'?gw={n}')
            tile = page.locator(f'.tile[data-game="{game["id"]}"]')
            tile.click()
            page.wait_for_function(GD_OPEN)
            check(query() == f'view=gameweek&gw={n}&game={game["id"]}', f'{w} {label}: URL {query()}')
            score = page.locator('.sc-score span').all_inner_texts()
            check(score == [str(game['home']['score']), str(game['away']['score'])], f'{w} {label}: score {score}')
            check(page.locator('.sc-team .rec').all_inner_texts() == [game['home']['record'], game['away']['record']], f'{w} {label}: records under the names')
            order = page.locator('#gameDetail .sec').evaluate_all('e => e.map(s => s.querySelector(".sc-line") ? "score" : s.querySelector("h3").textContent)')
            want_order = ['score', 'Match events', 'Team stats', 'Lineups', 'Player box score'] + (['Highlights'] if game['highlights'] else [])
            check(order == want_order, f'{w} {label}: sections {order}')
            rows = page.locator('#timelineSec tr.ev').evaluate_all('e => e.map(r => [r.dataset.type, r.dataset.team, r.querySelector(".em").textContent, r.querySelector(".eh").textContent.length > 0, r.querySelector(".run") ? r.querySelector(".run").textContent : ""])')
            hs, as_ = 0, 0
            exp_rows = []
            for e in game['events']:
                run = ''
                if e['type'] in ('goal', 'penalty_goal', 'own_goal'):
                    if e['team'] == game['home']['team']:
                        hs += 1
                    else:
                        as_ += 1
                    run = f'{hs}–{as_}'
                exp_rows.append([e['type'], e['team'], f'{e["minute"]}′{run}', e['team'] == game['home']['team'], run])
            check(rows == exp_rows, f'{w} {label}: {len(rows)} timeline rows (type, side, minute, running score) {[x for x in zip(rows, exp_rows) if x[0] != x[1]][:1]}')
            check(page.locator('#timelineSec .tag.og').count() == sum(e['type'] == 'own_goal' for e in game['events'])
                  and page.locator('#timelineSec .evi.g').count() == sum(e['type'] in ('goal', 'penalty_goal', 'own_goal') for e in game['events']), f'{w} {label}: OG tags and goal icons')
            if label == 'own goal':
                row = page.locator('#timelineSec tr.ev-own_goal').first
                benefit = og['team'] == game['home']['team']
                check(('(OG)' in row.inner_text() or 'OG' in row.inner_text()) and (row.locator('td.eh').inner_text() != '') == benefit,
                      f'{w} {label}: own goal listed on the benefiting team\'s side with an OG tag')
            statkeys = page.locator('.statrow').evaluate_all('e => e.map(s => s.dataset.stat)')
            check(statkeys == ['possessionPct', 'totalShots', 'shotsOnTarget', 'blockedShots', 'wonCorners', 'foulsCommitted', 'offsides', 'yellowCards', 'redCards', 'saves', 'totalPasses'],
                  f'{w} {label}: 11 team stat rows')
            shots = page.locator('.statrow[data-stat="totalShots"] .vals span').all_inner_texts()
            check(shots == [str(game['team_stats'][s]['totalShots']) for s in ('home', 'away')], f'{w} {label}: shots {shots}')
            # box score: starters then used substitutes, away second
            shown = page.evaluate(BOXES)
            labels = DATA[n]['box_labels']
            bad_rows, count, chips = [], 0, 0
            for side, srows in shown:
                exp = [('Starters', r) for r in game['box'][side] if r['starter']] + [('Substitutes used', r) for r in game['box'][side] if not r['starter']]
                if len(exp) != len(srows):
                    bad_rows.append((side, len(srows), len(exp)))
                for (group, r), got_row in zip(exp, srows):
                    want_row = [group, r['name'], chip_of(r['player_id']), href_of(r['player_id']), ['' if v is None else str(v) for v in r['stats']]]
                    chips += bool(want_row[2])
                    count += 1
                    if got_row != want_row:
                        bad_rows.append((side, got_row, want_row))
            check([x[0] for x in shown] == ['home', 'away'] and count and not bad_rows, f'{w} {label}: {count} box rows (home first) match the file, {chips} rating chips {bad_rows[:2]}')
            check(page.evaluate("() => [...document.querySelectorAll('.box .ovr:not(.none)')].every(e => { const d = document.createElement('i'); d.style.color = ratingColor(+e.textContent); return d.style.color === e.style.color })"),
                  f'{w} {label}: chips use ratingColor()')
            # lineups: 22 dots on the pitch, in the data's formations
            units = page.locator('#lpPitch .lp').count()
            forms = page.locator('.lp-head').inner_text()
            check(units == 22 and all(game['lineups'][s]['formation'] in forms for s in ('home', 'away')), f'{w} {label}: 22 dots on the pitch ({forms.strip()})')
            subs = page.locator('.subs .card').evaluate_all('e => e.map(c => [c.dataset.side, c.querySelectorAll(".row").length])')
            check(subs == [[s, len(game['lineups'][s]['subs'])] for s in ('home', 'away')], f'{w} {label}: bench lists {subs}')
            check(page.locator('.hl').count() == len(game['highlights']) and (page.locator('#hlSec').count() == 1) == bool(game['highlights']), f'{w} {label}: highlights ({len(game["highlights"])}), section hidden when empty')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w} {label}: panel open, no page scroll / overflow')
            shot(f'match_{label.replace(" ", "_")}')
            if label == 'own goal':
                page.evaluate("() => { const p = document.querySelector('.gd-body'); p.scrollTop += document.getElementById('lineupSec').getBoundingClientRect().top - p.getBoundingClientRect().top }")
                shot('lineups')
                page.reload()
                page.wait_for_function(GD_OPEN)
                check(page.locator('.tile.sel').get_attribute('data-game') == game['id'], f'{w}: ?game= reload reopens it')
                page.click('.gd-back')
                check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: Back closes and drops ?game=')
                tile.click()
                page.click('.gd-close')
                check(not page.evaluate(GD_OPEN), f'{w}: x closes')
                tile.click()
                page.keyboard.press('Escape')
                check(not page.evaluate(GD_OPEN), f'{w}: Esc closes')
                tile.click()
                page.mouse.click(5, h - 5)
                check(not page.evaluate(GD_OPEN), f'{w}: click outside closes')
                tile.click()
                tile.click()
                check(not page.evaluate(GD_OPEN), f'{w}: same tile toggles closed')
                go(f'?gw={n}&game=nope')
                check(not page.evaluate(GD_OPEN) and 'game=' not in page.url, f'{w}: unknown ?game= ignored')
                page.click(SEASON_BTN)
                check(page.evaluate(VISIBLE)['seasonPanel'] and 'game=' not in page.url, f'{w}: switching view drops the game')
        # the mini pitch of every stored match
        go()
        meas = page.evaluate(MEASURE_ALL)
        prob = []
        for m in meas:
            if 'units' not in m:
                prob.append((m['id'], 'no pitch'))
                continue
            px0, py0, px1, py1 = m['pitch']
            u = m['units']
            if len(u) != 22 or {(x['side'], x['place']) for x in u} != {(s, str(i)) for s in ('home', 'away') for i in range(1, 12)}:
                prob.append((m['id'], 'dots'))
                continue
            for x in u:
                a0, b0, a1, b1 = x['unit']
                if a0 < px0 or b0 < py0 or a1 > px1 or b1 > py1:
                    prob.append((m['id'], 'outside', x['side'], x['place']))
            def ov(r, s):
                return r[0] < s[2] - 0.5 and s[0] < r[2] - 0.5 and r[1] < s[3] - 0.5 and s[1] < r[3] - 0.5
            for i, x in enumerate(u):
                for y in u[i + 1:]:
                    pieces = lambda q: [q['dot'], q['name']] + ([q['off']] if q['off'] else [])
                    if any(ov(r, s) for r in pieces(x) for s in pieces(y)):
                        prob.append((m['id'], 'overlap', x['side'], x['place'], y['side'], y['place']))
        check(len(meas) == len(games) and not prob, f'{w}: mini pitch of all {len(meas)} matches: 22 dots, none (nor name pill) overlapping, all inside the pitch {prob[:9]} ({len(prob)} problems)')
        # list fallback for a missing / unmapped formation
        go(f'?gw={gw_of(hl_game)}&game={hl_game["id"]}')
        page.wait_for_function(GD_OPEN)
        for bad_formation in (None, '9-9-9'):
            page.evaluate("f => { const g = gwCache[currentGw].games.find(x => x.id === openGame); g.lineups.away.formation = f; openDetail(openGame); }", bad_formation)
            check(page.locator('#lpFallback').count() == 1 and page.locator('#lpPitch').count() == 0 and page.locator('#lpFallback .card .row').count() == 22,
                  f'{w}: formation {bad_formation!r} falls back to two lists of 11')
        page.reload()
        page.wait_for_function(GD_OPEN)

        # season tabs
        go('?view=season', '#leagueTable')
        got = page.locator('#leagueTable tr[data-team]').evaluate_all('e => e.map(r => [...r.querySelectorAll("td")].map(d => d.textContent.trim()).concat([r.dataset.band || ""]))')
        exp = [[str(r['rank']), r['name'], *map(str, (r['played'], r['wins'], r['draws'], r['losses'], r['gf'], r['ga'])), ('+' if r['gd'] > 0 else '') + str(r['gd']), str(r['points']), r['form'], r['band'] or '']
               for r in season['standings']]
        check(got == exp, f'{w}: table matches the season file {[x for x in zip(got, exp) if x[0] != x[1]][:1]}')
        bands = page.locator('#leagueTable tr[data-band] .band-cell').evaluate_all('e => e.map(c => getComputedStyle(c).boxShadow)')
        check(len(bands) == sum(1 for r in season['standings'] if r['band']) and all('rgb' in x for x in bands) and page.locator('#tableLegend span').count() == len({r['band'] for r in season['standings'] if r['band']}),
              f'{w}: {len(bands)} banded rows coloured, legend lists the {page.locator("#tableLegend span").count()} bands')
        check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: table, no page scroll / overflow')
        shot('table')
        for tab, key in (('scorers', 'goals'), ('assisters', 'assists')):
            page.click(f'[data-tab="{tab}"]')
            got = page.evaluate("() => [...document.querySelectorAll('#seasonBody .card .row')].map(r => [r.querySelector('.rk').textContent, r.querySelector('.nm').textContent, r.querySelector('.val').textContent, (r.querySelector('a') || { getAttribute: () => null }).getAttribute('href')])")
            exp = [[str(r['rank']), r['name'], str(r['value']), href_of(r['player_id'])] for r in season['leaders'][key]['rows']]
            check(got == exp and len(got) >= 10, f'{w}: {tab} ({len(got)} rows, ties share a rank) match the season file')
            check(page.evaluate(NOSCROLL) and page.evaluate(NOHSCROLL), f'{w}: {tab}, no scroll / overflow')
            shot(tab)
        hrefs = page.locator('.links a').evaluate_all('e => [...e].map(a => [a.textContent, a.href, a.target, a.rel])')
        check([x[0] for x in hrefs] == ['ESPN EPL', 'PremierLeague.com', 'FBref', 'r/PremierLeague', 'Premier League YouTube']
              and all(x[1].startswith('https://') and x[2] == '_blank' and 'noopener' in x[3] for x in hrefs), f'{w}: 5 outside links')
        go(f'?gw={gw_of(hl_game)}&game={hl_game["id"]}')
        page.wait_for_function(GD_OPEN)
        check('fantasy' not in page.content().lower(), f'{w}: no fantasy content')

        # links into PitchView: an on-pitch player and a not-on-the-pitch player
        pv = BASE + '/epl/pitch-view.html'
        cands = [r for s in ('home', 'away') for r in hl_game['box'][s] if mp(r['player_id'])]
        results = {}
        for r in cands:
            m = mp(r['player_id'])
            if len(results) == 2:
                break
            page.goto(f'{pv}?team={m["team_short"]}&player={m["player_id"]}')
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            st = page.evaluate("() => ({ open: document.body.classList.contains('sb-open'), name: (document.querySelector('#sbScroll .sb-name') || {}).textContent || '', "
                               "note: (document.querySelector('#sbScroll .sb-bench-note') || {}).textContent || '', selected: document.querySelectorAll('.player-card.selected').length })")
            kind = 'bench' if st['note'] else 'pitch'
            if kind not in results and st['open'] and m['name'].split()[0] in st['name']:
                results[kind] = (m['name'], st)
        for kind in ('pitch', 'bench'):
            check(kind in results, f'{w}: ReView link -> PitchView opens the {"normal" if kind == "pitch" else "not-in-the-lineup"} sidebar {results.get(kind, ("", ""))[0]}')
        go(f'?gw={gw_of(hl_game)}&game={hl_game["id"]}')
        page.wait_for_function(GD_OPEN)
        link = page.locator('.box:not(.subs) a.plink').first
        name = link.inner_text()
        with page.expect_navigation():
            link.click()
        page.wait_for_selector('body.sb-open .sb-name')
        check(name.split()[0] in page.inner_text('.sb-name'), f'{w}: clicking a box-score name opens PitchView on {name}')
        check(page.locator('a.view-btn[href="review.html"]').count() == 1, f'{w}: PitchView header ReView link')
        with page.expect_navigation():
            page.click('a.view-btn[href="review.html"]')
        page.wait_for_selector('.tile')
        check(page.url.split('?')[0].endswith('/epl/review.html'), f'{w}: ... goes to ReView')
        page.goto(BASE + '/index.html?sport=epl')
        page.wait_for_load_state('networkidle')
        check(page.get_attribute('#tableCard', 'href') == 'epl/review.html' and page.get_attribute('#tableCard', 'aria-disabled') is None, f'{w}: home page EPL ReView card')

        # ------------------------------------------------ PitchView "not on the pitch" card
        state = """() => ({ open: document.body.classList.contains('sb-open'), url: location.search,
            name: (document.querySelector('#sbScroll .sb-name') || {}).textContent || '',
            note: (document.querySelector('#sbScroll .sb-bench-note') || {}).textContent || '',
            subs: document.querySelectorAll('#sbScroll .sb-sub, #sbScroll .sort-toggle, #sbScroll .sb-cmp-actions').length,
            text: document.getElementById('sbScroll').textContent, selected: document.querySelectorAll('.player-card.selected').length })"""

        def visit(q):
            page.goto(pv + q)
            page.wait_for_selector('#playersLayer .player-card[data-pid]')
            page.wait_for_load_state('networkidle')
            return page.evaluate(state)

        def closed():
            st = page.evaluate(state)
            return not st['open'] and 'player=' not in st['url']

        for team in ('ARS', 'LIV', 'CHE'):
            visit(f'?team={team}')
            on = page.evaluate('ZONE_ORDER.map(z => getStarter(z)).filter(Boolean).map(p => String(p.id))')
            bench = [str(p['player_id']) for p in master.values() if p['team_short'] == team and str(p['player_id']) not in on]
            pid = bench[0]
            q = f'?team={team}&player={pid}'
            s = visit(q)
            check(s['open'] and master[pid]['name'].split()[0] in s['name'] and s['note'] == 'Not on the pitch in the current lineup', f'{w} {team}: {master[pid]["name"]} "{s["note"]}"')
            check(s['subs'] == 0 and 'Substitutes' not in s['text'], f'{w} {team}: no substitutes')
            check(f'player={pid}' in s['url'] and s['selected'] == 0 and page.evaluate(NOSCROLL), f'{w} {team}: ?player= kept, no card selected, no page scroll')
            page.screenshot(path=os.path.join(SHOTS, f'pitch_bench_{team}_{w}.png'))
            page.click('#sbScroll .sb-close')
            check(closed(), f'{w} {team}: x closes and clears ?player=')
            visit(q)
            page.keyboard.press('Escape')
            check(closed(), f'{w} {team}: Esc closes and clears ?player=')
            visit(q)
            page.locator('.court-canvas').click(position={'x': 8, 'y': 8})
            check(closed(), f'{w} {team}: empty-pitch click closes and clears ?player=')
            visit(q)
            page.select_option('#formationSelect', '442' if page.input_value('#formationSelect') != '442' else '433')
            page.wait_for_timeout(200)
            check(closed(), f'{w} {team}: formation change closes and clears ?player=')
            page.select_option('#formationSelect', '433')
            visit(q)
            page.locator('#playersLayer .player-card[data-pos="GK"] .player-dot').click()
            s = page.evaluate(state)
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1 and f'player={pid}' not in s['url'], f'{w} {team}: clicking an on-pitch player shows the normal sidebar')
            s = visit(f'?team={team}&player={on[0]}')
            check(s['note'] == '' and s['subs'] > 0 and s['selected'] == 1, f'{w} {team}: on-pitch ?player= unchanged')
            visit(q)
            page.evaluate("selectTeam(currentTeam === 'MCI' ? 'TOT' : 'MCI')")
            page.wait_for_timeout(400)
            check(closed(), f'{w} {team}: team switch closes and clears ?player=')
            check(not visit(f'?team=MCI&player={pid}')['open'] or team == 'MCI', f"{w} {team}: another team's player ignored")
        check(not visit('?team=ARS&player=nope')['open'], f'{w}: unknown id ignored')
        page.evaluate("localStorage.setItem('fieldview_epl_sidebar', 'off')")
        check(not visit(q)['open'], f'{w}: sidebar Off: ignored')
        page.evaluate("localStorage.removeItem('fieldview_epl_sidebar')")
        check(not errs, f'{w}: no page errors {errs}')
        page.context.close()

    serve = lambda body: (lambda r: r.fulfill(status=200, content_type='application/json', body=json.dumps(body)))

    # a simulated partial gameweek (finals + pending + postponed), a mid-gameweek view
    n = current
    base = json.loads(json.dumps(DATA[n]))
    moved = base['games'][-3:]
    base['games'] = base['games'][:-3]
    base.update(partial=True, games_remaining=2, pending=[{'id': 'p1', 'kickoff': '2026-12-12T20:00Z', 'state': 'pre', 'home': {'team': 'ARS'}, 'away': {'team': 'CHE'}},
                                                          {'id': 'p2', 'kickoff': '2026-12-13T15:30Z', 'state': 'in', 'home': {'team': 'LIV'}, 'away': {'team': 'MUN'}}],
                postponed=[{'id': 'x1', 'kickoff': '2026-12-10T20:00Z', 'status': 'Postponed', 'home': {'team': 'TOT'}, 'away': {'team': 'NEW'}}])
    fake_idx = json.loads(json.dumps(idx))
    fake_idx['gws'][str(n)].update(final=len(base['games']), pending=2, postponed=1)
    fake_idx['postponed'] = [{'id': 'x2', 'kickoff': '2026-12-11T20:00Z', 'status': 'Postponed', 'home': {'team': 'FUL'}, 'away': {'team': 'EVE'}}]
    page, errs = new_page()
    page.route(f'**/data/review/gw_{idx["season"]}_{n}.json', serve(base))
    page.route('**/data/review/index.json', serve(fake_idx))
    page.goto(BASE + '/epl/review.html')
    page.wait_for_selector('.tile')
    check(page.locator('#gwSelect option:checked').inner_text() == f'Gameweek {n} (in progress: 2 left)', f'partial gameweek: select label "{page.locator("#gwSelect option:checked").inner_text()}"')
    cap = page.inner_text('#caption')
    check(cap.startswith(f'Gameweek {n} so far, in progress: 2 matches left'), f'partial gameweek: caption "{cap}"')
    tiles = page.locator('.tile').evaluate_all('e => e.map(t => [t.className, t.querySelector(".t-status").textContent])')
    pend = [t for t in tiles if 'pending' in t[0]]
    check(len(tiles) == len(base['games']) + 3 and len(pend) == 2 and pend[0][1] == 'Sat 2:00 PM CT' and pend[1][1] == 'In progress at update'
          and sum('ppd' in t[0] for t in tiles) == 1 and any(t[1] == 'PPD · Postponed' for t in tiles), f'partial gameweek: pending, in-progress and postponed tiles {pend}')
    check(page.locator('.tile.pending .pts').all_inner_texts() == ['', '', '', ''], 'partial gameweek: no scores on unfinished tiles')
    check('Postponed, no gameweek yet: FUL v EVE' in page.inner_text('#looseNote'), 'index-level postponed match listed under the current gameweek')
    check(page.evaluate(NOSCROLL) and not errs, f'partial gameweek: no page scroll, no errors {errs}')
    page.context.close()

    # poisoned data everywhere
    poison = '<img src=x onerror=window.__pwn=1>'
    clean = 'window.__pwn === undefined && !document.querySelector("img[src=x]")'
    side = lambda team: {'team': team, 'name': poison, 'score': poison, 'winner': True, 'record': poison}
    pid = next(iter(master))
    who = {'id': poison, 'player_id': poison, 'name': poison}
    row = lambda p: {'id': poison, 'player_id': p, 'name': poison, 'pos': poison, 'starter': True, 'stats': ['9' + poison] * 11}
    starters = [{'place': i, 'pos': poison, 'id': poison, 'player_id': p, 'name': poison, 'jersey': poison, 'off': poison} for i, p in zip(range(1, 12), [None, '__proto__', poison, pid] * 3)]
    lineup = {'formation': '4-2-3-1', 'starters': starters, 'subs': [{'id': poison, 'player_id': poison, 'name': poison, 'jersey': poison, 'on': poison, 'for': poison, 'off': poison}]}
    ev = lambda t: {'minute': poison, 'type': t, 'team': poison, 'player': who, 'assist': who, 'for': who, 'text': poison}
    bad_gw = {'season': idx['season'], 'gw': current, 'fetched_at': poison, 'box_labels': ['G', 'A', 'SH', 'SOT', 'FC', 'FA', 'OFF', 'YC', 'RC', 'OG', poison],
              'games': [{'id': 'x1"' + poison, 'kickoff': poison, 'status': poison, 'venue': poison, 'gw': poison,
                         'home': side('ARS<b>'), 'away': side(poison), 'team_stats': {'home': {'totalShots': poison, 'possessionPct': poison, 'totalPasses': poison}, 'away': {}},
                         'lineups': {'home': lineup, 'away': {**lineup, 'formation': poison}},
                         'events': [ev(t) for t in ('goal', 'penalty_goal', 'own_goal', 'penalty_miss', 'yellow', 'second_yellow', 'red', 'sub', poison)],
                         'box': {'home': [row(p) for p in (None, '__proto__', poison, pid)], 'away': [row(None)]},
                         'highlights': [{'title': poison, 'thumbnail': 'javascript:alert(1)', 'url': 'javascript:alert(1)'},
                                        {'title': poison, 'thumbnail': 'https://x.invalid/"' + poison, 'url': 'https://x.invalid/"' + poison}]}],
              'pending': [{'id': poison, 'kickoff': poison, 'state': poison, 'home': {'team': poison}, 'away': {'team': poison}}], 'partial': True, 'games_remaining': poison}
    bad_season = json.loads(json.dumps(season))
    bad_season.update(label=poison, standings_updated=poison, leaders_updated=poison)
    for r in bad_season['standings']:
        r.update({k: poison for k in ('name', 'form', 'note', 'band')})
    for v in bad_season['leaders'].values():
        v['label'] = poison
        v['rows'][0].update(name=poison, rank=poison, team=poison, value=poison, player_id=poison)
    bad_master = {**master, pid: {**master[pid], 'team_short': poison, 'overall_rating': 80}}
    page, errs = new_page()
    page.route(f'**/data/review/gw_{idx["season"]}_*.json', serve(bad_gw))
    page.route('**/data/review/season_*.json', serve(bad_season))
    page.route('**/data/review/index.json', serve({**idx, 'label': poison, 'gws': {**idx['gws'], poison: {}}}))
    page.route('**/data/epl_players_master.json', serve(bad_master))
    page.goto(BASE + '/epl/review.html')
    page.wait_for_selector('.tile')
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.inner_text('#gwPanel') and page.inner_text('#caption').endswith('as of unknown'), 'poisoned gameweek renders as text')
    page.locator('button.tile').first.click()
    page.wait_for_function(GD_OPEN)
    page.wait_for_timeout(300)
    check(page.evaluate(clean) and poison in page.locator('.box .nm').first.inner_text() and poison in page.inner_text('#timelineSec') and poison in page.inner_text('.gd-when'),
          'poisoned box score, timeline and panel render as text')
    check(page.locator('.hl').count() == 1, 'non-https highlight URL dropped')
    page.keyboard.press('Escape')
    page.click(SEASON_BTN)
    for tab in ('table', 'scorers', 'assisters'):
        page.click(f'[data-tab="{tab}"]')
        page.wait_for_timeout(300)
        check(page.evaluate(clean) and poison in page.inner_text('#seasonBody'), f'poisoned {tab} tab renders as text')
    check(not errs, f'poisoned data: no page errors {errs}')
    page.context.close()

    # missing season file: the gameweek view still works
    page, errs = new_page()
    page.route('**/data/review/season_*.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/epl/review.html')
    page.wait_for_selector('.tile')
    for tab in ('table', 'scorers', 'assisters'):
        page.click(SEASON_BTN)
        page.click(f'[data-tab="{tab}"]')
        check('No data' in page.inner_text('#seasonBody'), f'missing season file: {tab} message')
    page.click(GW_BTN)
    check(page.locator('button.tile').count() == len(DATA[current]['games']) and not errs, f'missing season file: gameweek view renders {errs}')
    check(page.locator('header.header').get_by_text('Credits').count() >= 1, 'Credits & disclaimer link in header')
    page.context.close()
    page, errs = new_page()
    page.route(f'**/data/review/gw_{idx["season"]}_{current}.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/epl/review.html')
    page.wait_for_selector('#gwPanel .msg:has-text("Could not load")')
    page.click('#prevGw')
    page.wait_for_selector('.tile')
    check(not errs, 'missing gameweek file: message, arrows still work')
    page.context.close()
    page, errs = new_page()
    page.route('**/data/review/index.json', lambda r: r.fulfill(status=404, body=''))
    page.goto(BASE + '/epl/review.html')
    page.wait_for_selector('#gwPanel .msg:has-text("No ReView data")')
    check(not errs and not page.locator('#gwNav').is_visible(), 'missing index: message, no gameweek controls')
    b.close()
print('\nFAILS:', fails if fails else 'none')
sys.exit(1 if fails else 0)
