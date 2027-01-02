"""
Soccer parsing for the ReView scrapers (EPL now; MLS later): one ESPN soccer scoreboard event + its summary
-> one match record. League specifics (team codes, player mapping, which games are shown, how matches are
grouped: gameweeks for the EPL) stay in the league's scraper, which passes a `sp` object with

    sp.team(abbr)                  our team code for an ESPN team abbreviation
    sp.person(athlete, team, pos, count=True)   {id, player_id, name} for an ESPN athlete dict

Match schema (see epl/PROJECT.md "ReView (EPL)"):
  id, kickoff, status, venue, home/away {team, name, score, winner, record},
  lineups {home|away: {formation, starters[{place, pos, id, player_id, name, jersey, off}],
                       subs[{id, player_id, name, jersey, on, for, off}]}},
  team_stats {home, away}, events[], box {home|away: [{id, player_id, name, pos, starter, stats[]}]},
  highlights[]; box column labels (BOX_LABELS) are stored once per file by the caller.
Own goals credit the team that benefited (ESPN's key event team) and are never player goals.
"""
import re

import espn_review as espn
from espn_review import sides

# (our label, ESPN stat name): the box score columns, in this order. Goalkeepers carry saves, outfield players offsides.
BOX_COLS = [('G', 'totalGoals'), ('A', 'goalAssists'), ('SH', 'totalShots'), ('SOT', 'shotsOnTarget'),
            ('FC', 'foulsCommitted'), ('FA', 'foulsSuffered'), ('OFF', 'offsides'), ('YC', 'yellowCards'),
            ('RC', 'redCards'), ('OG', 'ownGoals'), ('SV', 'saves')]
BOX_LABELS = [c for c, _ in BOX_COLS]
# ESPN's team statistics we keep (of 28)
TEAM_STAT_KEYS = ['possessionPct', 'totalShots', 'shotsOnTarget', 'blockedShots', 'wonCorners', 'foulsCommitted',
                  'offsides', 'yellowCards', 'redCards', 'saves', 'totalPasses', 'accuratePasses']
STATUS_LABEL = {'STATUS_FULL_TIME': 'FT', 'STATUS_FINAL_AET': 'AET', 'STATUS_FINAL_PEN': 'FT-Pens'}
UNPLAYED = {'STATUS_POSTPONED': 'postponed', 'STATUS_CANCELED': 'postponed', 'STATUS_ABANDONED': 'abandoned',
            'STATUS_SUSPENDED': 'abandoned'}
# ESPN's slot labels -> a coarse position group (G / D / M / F); unknown (substitutes) -> None
SLOT_GROUP = {'G': 'G', 'RB': 'D', 'LB': 'D', 'CD': 'D', 'CD-L': 'D', 'CD-R': 'D', 'SW': 'D',
              'DM': 'M', 'CM': 'M', 'CM-L': 'M', 'CM-R': 'M', 'LM': 'M', 'RM': 'M', 'AM': 'M', 'AM-L': 'M', 'AM-R': 'M',
              'F': 'F', 'CF': 'F', 'CF-L': 'F', 'CF-R': 'F', 'LF': 'F', 'RF': 'F'}


def state_of(ev):
    """final | postponed | abandoned | pending"""
    status = ev['competitions'][0]['status']['type']
    if status.get('name') in UNPLAYED:
        return UNPLAYED[status['name']]
    return 'final' if status.get('completed') else 'pending'


def num(v):
    """ESPN's numeric strings -> int / float (None when empty)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else round(f, 2)


def minute(clock):
    """"90'+5'" -> "90+5", "12'" -> "12"."""
    s = (clock or {}).get('displayValue') or ''
    m = re.match(r"^(\d+)'(?:\+(\d+)')?$", s.strip())
    if not m:
        return s.replace("'", '') or None
    return m.group(1) + (f'+{m.group(2)}' if m.group(2) else '')


def _slot(player):
    pos = player.get('position')
    return pos.get('abbreviation') if isinstance(pos, dict) else None


def event_type(ke):
    """Our event type for an ESPN key event, or None for kick-off / half-time / delays..."""
    t = (ke.get('type') or {}).get('type') or ''
    if t == 'own-goal':
        return 'own_goal'
    if t == 'penalty---scored':
        return 'penalty_goal'
    if t.startswith('penalty---'):
        return 'penalty_miss'
    if t == 'goal' or t.startswith('goal---'):
        return 'goal'
    if t == 'yellow-card':
        return 'yellow'
    if t == 'red-card':
        return 'second_yellow' if 'second yellow' in (ke.get('text') or '').lower() else 'red'
    if t == 'substitution':
        return 'sub'
    return None


def parse_events(sp, summary, team_by_id):
    """key events -> events[] in ESPN's (chronological) order."""
    out = []
    for ke in summary.get('keyEvents') or []:
        typ = event_type(ke)
        if typ is None:
            if ke.get('scoringPlay'):
                raise ValueError(f'unknown scoring event type {(ke.get("type") or {}).get("type")}')
            continue
        team = team_by_id.get(str((ke.get('team') or {}).get('id')))
        parts = [p.get('athlete') for p in ke.get('participants') or [] if p.get('athlete')]
        if not parts or team is None:
            raise ValueError(f'event {ke.get("id")} ({typ}) has no player or team')
        ev = {'minute': minute(ke.get('clock')), 'type': typ, 'team': team}
        if typ == 'sub':  # ESPN lists the player coming on first, then the one going off
            ev['player'] = sp.person(parts[0], team, None, count=False)
            ev['for'] = sp.person(parts[1], team, None, count=False) if len(parts) > 1 else None
            ev['assist'] = None
        else:
            # an own goal's participant plays for the OTHER team (the key event team is the beneficiary)
            who_team = [t for t in team_by_id.values() if t != team][0] if typ == 'own_goal' else team
            ev['player'] = sp.person(parts[0], who_team, None, count=False)
            ev['assist'] = (sp.person(parts[1], team, None, count=False)
                            if len(parts) > 1 and typ in ('goal', 'penalty_goal') else None)
        ev['text'] = ke.get('text')
        out.append(ev)
    return out


def parse_lineups(sp, summary, team_by_side, events):
    """rosters -> (lineups {side: {formation, starters, subs}}, box {side: rows}). Unused substitutes are in subs only."""
    on_off = {}  # espn id -> {'on': minute, 'for': person, 'off': minute}
    for e in events:
        if e['type'] != 'sub':
            continue
        if e['player'] and e['player']['id']:
            on_off.setdefault(e['player']['id'], {}).update({'on': e['minute'], 'for': e['for']})
        if e['for'] and e['for']['id']:
            on_off.setdefault(e['for']['id'], {})['off'] = e['minute']
    lineups, box = {}, {}
    for r in summary.get('rosters') or []:
        side = r.get('homeAway')
        team = team_by_side.get(side)
        if team is None:
            continue
        starters, subs, rows = [], [], []
        for p in r.get('roster') or []:
            a = p.get('athlete') or {}
            slot = _slot(p)
            who = sp.person(a, team, slot)
            stats = {s['name']: s.get('value') for s in p.get('stats') or []}
            played = bool(p.get('starter')) or bool(p.get('subbedIn')) or (stats.get('appearances') or 0) >= 1
            moves = on_off.get(who['id'], {})
            if p.get('starter'):
                place = num(p.get('formationPlace'))
                starters.append({'place': place, 'pos': slot, 'id': who['id'], 'player_id': who['player_id'],
                                 'name': who['name'], 'jersey': num(p.get('jersey')), 'off': moves.get('off')})
            else:
                subs.append({'id': who['id'], 'player_id': who['player_id'], 'name': who['name'],
                             'jersey': num(p.get('jersey')), 'on': moves.get('on'),
                             'for': (moves.get('for') or {}).get('name'), 'off': moves.get('off')})
            if played:
                rows.append({'id': who['id'], 'player_id': who['player_id'], 'name': who['name'],
                             'pos': slot if p.get('starter') else 'SUB', 'starter': bool(p.get('starter')),
                             'stats': [num(stats.get(k)) for _, k in BOX_COLS]})
        starters.sort(key=lambda s: (s['place'] is None, s['place'] or 0))
        subs.sort(key=lambda s: (s['on'] is None, s['name'] or ''))
        lineups[side] = {'formation': r.get('formation'), 'starters': starters, 'subs': subs}
        box[side] = rows
    return lineups, box


def parse_game(sp, ev, summary):
    """-> (box labels or None, match). Raises when the summary is unusable."""
    comp = ev['competitions'][0]
    teams = sides(comp)
    status = comp['status']['type']
    out = {'id': ev['id'], 'kickoff': ev['date'], 'status': STATUS_LABEL.get(status.get('name'), status.get('detail')),
           'venue': (comp.get('venue') or {}).get('fullName')}
    team_by_id, team_by_side = {}, {}
    for side in ('home', 'away'):
        c = teams[side]
        code = sp.team(c['team']['abbreviation'])
        team_by_id[str(c['team']['id'])] = code
        team_by_side[side] = code
        record = next((r.get('summary') for r in c.get('records') or [] if r.get('type') in ('total', 'ytd')), None)
        out[side] = {'team': code, 'name': c['team'].get('displayName'), 'score': int(c['score']),
                     'winner': bool(c.get('winner')), 'record': record}
    ts = {}
    for t in (summary.get('boxscore') or {}).get('teams') or []:
        code = sp.team(t['team']['abbreviation'])
        stats = {s['name']: num(s.get('displayValue')) for s in t.get('statistics') or []}
        ts['home' if code == team_by_side['home'] else 'away'] = {k: stats[k] for k in TEAM_STAT_KEYS if k in stats}
    if not (ts.get('home') and ts.get('away')):
        raise ValueError(f'game {ev["id"]}: no team stats')
    out['team_stats'] = {'home': ts['home'], 'away': ts['away']}
    # lineups first (they count toward the player-match rate), then the events, which reuse those answers
    events_probe = parse_events_after_lineups(sp, summary, team_by_side, team_by_id)
    out['lineups'], out['events'], out['box'] = events_probe
    out['highlights'] = espn.highlights(summary, comp)
    check_game(out)
    if len(out['lineups']) != 2 or any(len(l['starters']) != 11 for l in out['lineups'].values()):
        raise ValueError(f'game {ev["id"]}: lineups are incomplete')
    return BOX_LABELS, out


def parse_events_after_lineups(sp, summary, team_by_side, team_by_id):
    """Lineups need the sub events (minutes on / off), events need the lineups' player mapping: events are parsed
    twice, the first pass silently, so the lineup pass is the one that counts toward the match rate."""
    first = parse_events(sp, summary, team_by_id)
    lineups, box = parse_lineups(sp, summary, team_by_side, first)
    events = parse_events(sp, summary, team_by_id)  # again: now every id has the lineup's answer
    return lineups, events, box


def check_game(game):
    """Warnings only: goals credited per team vs the final score, box goals vs events."""
    for side in ('home', 'away'):
        t = game[side]
        goals = sum(1 for e in game['events'] if e['team'] == t['team'] and e['type'] in ('goal', 'penalty_goal', 'own_goal'))
        if goals != t['score']:
            print(f'  WARN: game {game["id"]} {t["team"]}: {goals} goal events, final score {t["score"]}')
        box_goals = sum((r['stats'][0] or 0) for r in game['box'].get(side, []))
        own = sum((r['stats'][BOX_LABELS.index('OG')] or 0) for r in game['box'].get('away' if side == 'home' else 'home', []))
        if box_goals + own != t['score']:
            print(f'  WARN: game {game["id"]} {t["team"]}: box goals {box_goals} + opposing own goals {own}, final score {t["score"]}')
