"""Phase 2: recreate build_master.py's matching logic against the DuckDB
tables Phase 1 (build_db.py) loaded, writing results into a `player_match`
table -- one row per final (post-dedup) player, keyed to the winning raw
ourlads_players.row_id.

Reuses build_master.py's pure matching functions and constants directly
(find_gsis, find_madden_player, _match_in_df, find_pfr_id,
find_spotrac_contract, NAME_ALIASES, STAT_MAP, position maps, etc.) so the
matching RULES are literally the same code, not a transcription. Only the
data-loading side is swapped from live scrapes/JSON files to the DB
snapshot Phase 1 captured. build_master.py itself is untouched and still
runs standalone -- this script is additive, run side by side with it for
Phase 2's parity verification.
"""
import json
import os
import re

import duckdb
import pandas as pd

from build_master import (
    SEASON, NAME_ALIASES, MADDEN_NAME_ALIASES, SKIP_POSITIONS, MADDEN_TEAM_MAP, SNAP_POS_MAP,
    SPOTRAC_POS_MAP, CROSSWALK_POS_ALIASES, ROSTERS_POS_ALIASES,
    normalize_team, build_madden_pos_ranks, find_madden_player, find_gsis,
    find_pfr_id, find_spotrac_contract, find_roster_gsis_for_ol,
    find_espn_qbr, format_height,
)
from name_utils import normalize_name, normalize_for_matching, normalize_madden

DB_PATH = os.path.join('nfl', 'data', 'fieldview.duckdb')

# OurLads' reserve/practice-squad rows use generic labels that
# scrape_depth's SLOT_MAPs don't cover, so they land as standard_pos 'DEF'.
# 'CE' is ambiguous (Terrion Arnold, a CB, sits under it), so it and the
# status labels (SUS, LEFT) fall through to the Madden position.
INJURED_SECTIONS = {'PUP', 'IR', 'NFI', 'PUP-R', 'DFR', 'PS/IR'}
RESERVE_LABEL_MAP = {'ED': 'EDGE', 'CB': 'CB', 'S': 'S', 'LB': 'LB', 'OG': 'OL'}
MADDEN_POS_MAP = {
    'QB': 'QB', 'HB': 'RB', 'FB': 'RB', 'WR': 'WR', 'TE': 'TE',
    'LT': 'OL', 'LG': 'OL', 'C': 'OL', 'RG': 'OL', 'RT': 'OL',
    'LEDG': 'EDGE', 'REDG': 'EDGE', 'DT': 'DI',
    'MIKE': 'LB', 'WILL': 'LB', 'SAM': 'LB',
    'CB': 'CB', 'FS': 'S', 'SS': 'S',
}


def load_madden_from_db(con):
    """DB-backed equivalent of build_master.load_madden() -- same output
    shape (dict of team abbr -> list of normalized madden player dicts),
    sourced from the madden_ratings table instead of madden.json directly."""
    df = con.execute("SELECT * FROM madden_ratings").fetchdf()
    by_team = {}
    for _, p in df.iterrows():
        abbr = MADDEN_TEAM_MAP.get(p.get('team.label', ''))
        if not abbr:
            continue
        full_name = f"{p['firstName']} {p['lastName']}"
        by_team.setdefault(abbr, []).append({
            "full_name": full_name,
            "team": abbr,
            "normalized": normalize_madden(full_name),
            "overall": p['overallRating'],
            "jersey": p.get('jerseyNum'),
            "age": p.get('age'),
            "years_pro": p.get('yearsPro'),
            "position": p.get('position.shortLabel', ''),
        })
    return by_team


def find_madden_duplicate_names_from_db(con):
    """DB-backed equivalent of build_master.find_madden_duplicate_names() --
    reads the ourlads_players table (all rows, all positions, mirroring the
    original's unfiltered read of every nfl/data/*.json depth_chart entry)
    instead of the team files directly."""
    df = con.execute("SELECT abbr, name FROM ourlads_players").fetchdf()
    teams_by_name = {}
    for _, row in df.iterrows():
        key = normalize_madden(row['name'])
        teams_by_name.setdefault(key, set()).add(row['abbr'])
    return {name for name, teams in teams_by_name.items() if len(teams) > 1}


def load_gsis_crosswalk_from_db(con):
    df = con.execute("SELECT * FROM gsis_crosswalk").fetchdf()
    df = df[df['gsis_id'].notna()].copy()
    df['team_norm'] = df['team'].apply(normalize_team)
    df['name_norm'] = df['name'].apply(
        lambda n: normalize_for_matching(normalize_name(str(n))))
    return df


def _initial_last(name):
    """(first initial, last name) normalized, for the nickname tier (Que -> Quandarrius Robinson)."""
    toks = [t for t in normalize_name(str(name)).split() if t.lower().strip('.') not in ('jr', 'sr', 'ii', 'iii', 'iv', 'v')]
    if len(toks) < 2:
        return None
    return toks[0][0].lower(), normalize_for_matching(toks[-1])


def build_draft_pick_lookup(con):
    """(season, round) -> {name_norm: [overall pick, ...]} from nflreadpy's draft picks table.
    Empty dict if the table is missing (older DB) -- the fallback then does nothing."""
    try:
        df = con.execute("SELECT * FROM nflreadpy_draft_picks").fetchdf()
    except Exception:
        return {}
    out = {}
    for _, r in df.iterrows():
        if pd.isna(r['pick']) or not r['pfr_player_name']:
            continue
        key = (int(r['season']), int(r['round']))
        out.setdefault(key, {}).setdefault(
            normalize_for_matching(normalize_name(str(r['pfr_player_name']))), []).append(int(r['pick']))
        ini = _initial_last(r['pfr_player_name'])
        if ini:
            out.setdefault(key + ('init',), {}).setdefault(ini, []).append(int(r['pick']))
    return out


def draft_pick_fallback(entry, lookup):
    """For a drafted player ('<yy>/<round>' attainment) with no draft_pick: unique (name, year, round) match.
    Tries the aliased name, then the player's own name; accepts only a single candidate. Returns (pick, year) or None."""
    m = re.match(r'^(\d\d)/([1-7])\*?$', str(entry.get('_attainment') or ''))
    if not m:
        return None
    year, rnd = 2000 + int(m.group(1)), int(m.group(2))
    names = lookup.get((year, rnd), {})
    own = entry['canonical_name']
    for nm in (NAME_ALIASES.get(own), MADDEN_NAME_ALIASES.get(own), own):
        if not nm:
            continue
        c = names.get(normalize_for_matching(normalize_name(nm)))
        if c and len(set(c)) == 1:
            return c[0], year
    # nickname tier: same first initial + same last name, unique within the year and round
    ini = _initial_last(own)
    c = lookup.get((year, rnd, 'init'), {}).get(ini) if ini else None
    if c and len(set(c)) == 1:
        return c[0], year
    return None


def build_draft_round_lookup(con):
    """draft_round sources from nflreadpy's draft picks table: gsis_id -> round, (season, overall pick) -> round,
    and season -> {name_norm: [round, ...]} for the name tier. Empty dicts if the table is missing."""
    try:
        df = con.execute("SELECT * FROM nflreadpy_draft_picks").fetchdf()
    except Exception:
        return {}, {}, {}
    by_gsis, by_pick, by_name = {}, {}, {}
    for _, r in df.iterrows():
        if pd.isna(r['round']):
            continue
        rnd = int(r['round'])
        if isinstance(r.get('gsis_id'), str) and r['gsis_id']:
            by_gsis.setdefault(r['gsis_id'], rnd)
        if pd.notna(r['pick']):
            by_pick[(int(r['season']), int(r['pick']))] = rnd
        if r['pfr_player_name']:
            by_name.setdefault(int(r['season']), {}).setdefault(
                normalize_for_matching(normalize_name(str(r['pfr_player_name']))), []).append(rnd)
    return by_gsis, by_pick, by_name


ATTAIN_ROUND = re.compile(r'^(\d\d)/([1-7])\*?$')


def draft_round_for(entry, gid, lookups):
    """Draft round, independent of attainment: nflreadpy draft picks by gsis (OL: the recovered roster gsis), then
    (draft year, overall pick), then a unique name (aliases, own name) in the draft year's class, then the round in
    attainment. An attainment that is present but not '<yy>/<round>' (U/, P/, W/, T/, CC/, CF26, SF26: how he was acquired,
    which says nothing reliable about being drafted -- Jedrick Wills is 'P/Buf', a 2020 first-rounder) skips the name tier,
    so those players get a round only from an id-based source.
    Returns (round, source) or (None, None)."""
    by_gsis, by_pick, by_name = lookups
    if gid and gid in by_gsis:
        return by_gsis[gid], 'gsis'
    year, pick = entry.get('draft_year'), entry.get('draft_pick')
    if year and pick and (year, pick) in by_pick:
        return by_pick[(year, pick)], 'pick'
    att = entry.get('_attainment')
    att = att if isinstance(att, str) and att.strip() else None
    m = ATTAIN_ROUND.match(att or '')
    if year and (att is None or m):
        own = entry['canonical_name']
        for nm in (NAME_ALIASES.get(own), MADDEN_NAME_ALIASES.get(own), own):
            if not nm:
                continue
            c = by_name.get(year, {}).get(normalize_for_matching(normalize_name(nm)))
            if c and len(set(c)) == 1:
                return c[0], 'name'
    if m:
        return int(m.group(2)), 'attainment'
    return None, None


def load_nflreadpy_rosters_from_db(con):
    df = con.execute("SELECT * FROM nflreadpy_rosters").fetchdf()
    df = df[df['gsis_id'].notna()].copy()
    df = df.rename(columns={'full_name': 'player_name'})
    df['name_norm'] = df['player_name'].apply(
        lambda n: normalize_for_matching(normalize_name(str(n))))
    df['team_norm'] = df['team'].apply(normalize_team)
    df['position'] = df['position'].fillna('')
    return df


def load_spotrac_contracts_from_db(con):
    df = con.execute("SELECT * FROM spotrac_contracts").fetchdf()
    df['standard_pos'] = df['pos'].map(SPOTRAC_POS_MAP)
    df = df[df['standard_pos'].notna()].copy()
    df['row_idx'] = df.index
    return df


def load_snap_shares_from_db(con):
    snaps = con.execute("SELECT * FROM snap_counts").fetchdf()

    total_snaps = (snaps['offense_snaps'].fillna(0)
                   + snaps['defense_snaps'].fillna(0)
                   + snaps['st_snaps'].fillna(0))
    played = snaps[total_snaps > 0]

    season_avg = played.groupby('pfr_player_id').agg(
        offense_pct=('offense_pct', 'mean'),
        defense_pct=('defense_pct', 'mean'),
    )

    crosswalk = snaps[snaps['pfr_player_id'].notna()][
        ['player', 'team', 'position', 'pfr_player_id']
    ].drop_duplicates(subset='pfr_player_id', keep='last').copy()
    crosswalk['standard_pos'] = crosswalk['position'].map(SNAP_POS_MAP)
    crosswalk = crosswalk[crosswalk['standard_pos'].notna()]
    crosswalk['name_norm'] = crosswalk['player'].apply(
        lambda n: normalize_for_matching(normalize_name(str(n))))
    crosswalk['team_norm'] = crosswalk['team'].apply(normalize_team)

    return season_avg, crosswalk


def load_injuries_from_db(con):
    """Per gsis_id, the most recent week's row carrying real injury-report
    data -- rows where both report_status and report_primary_injury are
    null are a normal healthy-scratch entry, not real data, and are
    skipped rather than overwriting an earlier real row."""
    df = con.execute("SELECT * FROM injuries").fetchdf()
    df = df[df['report_status'].notna() | df['report_primary_injury'].notna()]
    df = df.sort_values('week').drop_duplicates(subset='gsis_id', keep='last')
    return df.set_index('gsis_id').to_dict('index')


def load_penalties_from_db(con):
    """Season penalty counts (Offensive Holding + False Start only --
    see build_db.py's load_penalties()) keyed by gsis_id -- already in
    the right format, no name/team matching needed."""
    df = con.execute("SELECT * FROM penalties").fetchdf()
    return df.groupby('penalty_player_id').size().to_dict()


def load_qb_dropback_stats_from_db(con):
    df = con.execute("SELECT * FROM qb_dropback_stats").fetchdf()
    return df.set_index('passer_player_id').to_dict('index')


def load_ngs_passing_from_db(con):
    df = con.execute("SELECT * FROM ngs_passing").fetchdf()
    return df.set_index('player_gsis_id').to_dict('index')


def load_qbr_from_db(con):
    """Mirrors load_spotrac_contracts_from_db()'s indexing pattern --
    needs name_norm/team_norm columns added for find_espn_qbr()'s
    fuzzy match, since qbr_ratings has no standard_pos column of its
    own (every row is already a QB)."""
    df = con.execute("SELECT * FROM qbr_ratings").fetchdf()
    df['standard_pos'] = 'QB'
    df['name_norm'] = df['name'].apply(
        lambda n: normalize_for_matching(normalize_name(str(n))))
    df['team_norm'] = df['team'].apply(normalize_team)
    df['row_idx'] = df.index
    return df


def load_ngs_rushing_from_db(con):
    df = con.execute("SELECT * FROM ngs_rushing").fetchdf()
    return df.set_index('player_gsis_id').to_dict('index')


def load_pfr_rb_stats_from_db(con):
    df = con.execute("SELECT * FROM pfr_rb_stats").fetchdf()
    return df.set_index('pfr_id').to_dict('index')


def load_pfr_def_stats_from_db(con):
    df = con.execute("SELECT * FROM pfr_def_stats").fetchdf()
    return df.set_index('pfr_id').to_dict('index')


def load_def_snaps_from_db(con):
    df = con.execute("SELECT * FROM def_snaps_season").fetchdf()
    return df.set_index('pfr_id')['defense_snaps'].to_dict()


def load_def_season_stats_from_db(con):
    df = con.execute("SELECT * FROM def_season_stats").fetchdf()
    return df.set_index('player_id').to_dict('index')


def load_target_share_from_db(con):
    """Keyed by nflreadpy's own player_id -- confirmed real (00-XXXXXXX
    gsis_id format, same as every gid elsewhere in this pipeline), so no
    separate resolution is needed here. Covers RB, WR, and TE -- the
    underlying table isn't RB-only (see build_db.py's load_target_share())."""
    df = con.execute("SELECT * FROM target_share").fetchdf()
    return df.set_index('player_id').to_dict('index')


def load_pfr_wr_te_stats_from_db(con):
    df = con.execute("SELECT * FROM pfr_wr_te_stats").fetchdf()
    return df.set_index('pfr_id').to_dict('index')


def load_adv_volume_from_db(con):
    """gsis_id -> {"<season>": {"att": n, "car": n, "tgt": n}} for the seasons
    the offense advanced stats came from (see build_db.py's load_adv_volume());
    a missing value is omitted, never zero-filled."""
    df = con.execute("SELECT * FROM adv_volume").fetchdf()
    out = {}
    for r in df.itertuples():
        d = {k: int(v) for k, v in (('att', r.att), ('car', r.car), ('tgt', r.tgt)) if pd.notna(v)}
        if d:
            out.setdefault(r.player_id, {})[str(int(r.season))] = d
    return out


def load_ngs_receiving_from_db(con):
    df = con.execute("SELECT * FROM ngs_receiving").fetchdf()
    return df.set_index('player_gsis_id').to_dict('index')


def build_match():
    con = duckdb.connect(DB_PATH)

    crosswalk = load_gsis_crosswalk_from_db(con)
    rosters = load_nflreadpy_rosters_from_db(con)
    spotrac_df = load_spotrac_contracts_from_db(con)
    snap_shares, snap_crosswalk = load_snap_shares_from_db(con)
    injuries_by_gsis = load_injuries_from_db(con)
    penalty_counts = load_penalties_from_db(con)
    qb_dropback_stats = load_qb_dropback_stats_from_db(con)
    ngs_passing = load_ngs_passing_from_db(con)
    qbr_df = load_qbr_from_db(con)
    ngs_rushing = load_ngs_rushing_from_db(con)
    pfr_rb_stats = load_pfr_rb_stats_from_db(con)
    target_share_by_gsis = load_target_share_from_db(con)
    pfr_wr_te_stats = load_pfr_wr_te_stats_from_db(con)
    ngs_receiving = load_ngs_receiving_from_db(con)
    adv_volume = load_adv_volume_from_db(con)
    pfr_def_stats = load_pfr_def_stats_from_db(con)
    def_snaps = load_def_snaps_from_db(con)
    def_season_stats = load_def_season_stats_from_db(con)

    madden_by_team = load_madden_from_db(con)
    madden_pos_ranks = build_madden_pos_ranks(madden_by_team)
    all_madden_players = [p for players in madden_by_team.values() for p in players]
    madden_duplicate_names = find_madden_duplicate_names_from_db(con)

    ourlads = con.execute(
        "SELECT * FROM ourlads_players ORDER BY row_id"
    ).fetchdf()

    nb_safeties = []
    inj_dropped = []
    def_outcomes = {'label': [], 'madden': [], 'dropped': []}
    master = {}  # player_key -> match result dict (mirrors build_master's dedup)

    for _, p in ourlads.iterrows():
        if p['ourlads_pos'] in SKIP_POSITIONS:
            continue

        raw_name = p['name']
        if not raw_name:
            continue

        canonical_name = normalize_name(raw_name)
        standard_pos = p['standard_pos'] or ''
        abbr = p['abbr']
        is_inj_section = p['ourlads_pos'] in INJURED_SECTIONS

        madden_is_dup = normalize_madden(raw_name) in madden_duplicate_names
        mp = find_madden_player(raw_name, madden_by_team.get(abbr, []),
                                 all_madden_players,
                                 allow_cross_team=not madden_is_dup)
        madden_rank_info = madden_pos_ranks.get((mp["normalized"], mp["team"])) if mp else None

        # scrape_depth tags every NB (nickel) row 'CB' -- its own Madden-based
        # S resolution runs before Madden is joined, so never fires. Safeties
        # keep standard_slot 'NB' but get standard_pos 'S'.
        if (p['ourlads_pos'] == 'NB' and standard_pos == 'CB'
                and mp and mp['position'] in ('FS', 'SS', 'S')):
            standard_pos = 'S'
            nb_safeties.append((canonical_name, abbr))
        elif standard_pos == 'DEF':
            resolved = RESERVE_LABEL_MAP.get(p['ourlads_pos'])
            how = 'label'
            if not resolved:
                resolved = MADDEN_POS_MAP.get(mp['position']) if mp else None
                how = 'madden'
            if not resolved:
                def_outcomes['dropped'].append((canonical_name, abbr, p['ourlads_pos']))
                if is_inj_section:
                    inj_dropped.append((canonical_name, abbr, p['ourlads_pos']))
                continue
            def_outcomes[how].append((canonical_name, abbr, p['ourlads_pos'], resolved))
            standard_pos = resolved

        gsis_id, confidence = find_gsis(
            canonical_name, standard_pos, abbr, crosswalk, rosters)
        # OurLads' NB row is a nickel slot, not a position: the crosswalk may
        # list an NB player as either 'S' (Derwin James, Kyle Hamilton) or
        # 'CB' (Jalen Ramsey, retagged S above), so try the other one.
        if not gsis_id and p['ourlads_pos'] == 'NB' and standard_pos in ('CB', 'S'):
            gsis_id, confidence = find_gsis(
                canonical_name, 'CB' if standard_pos == 'S' else 'S', abbr, crosswalk, rosters)

        if gsis_id:
            player_key = gsis_id
        else:
            safe = re.sub(r'[^a-z0-9]', '-', normalize_for_matching(canonical_name))
            safe = re.sub(r'-+', '-', safe).strip('-')
            player_key = f"{safe}-{standard_pos.lower()}-{abbr.lower()}"

        depth = p['depth'] if pd.notna(p['depth']) else 99
        if player_key in master:
            # An injured-list row never displaces (and is replaced by) a real
            # depth-chart row for the same player.
            if is_inj_section:
                continue
            if not master[player_key]['inj_section'] and depth >= master[player_key]['depth']:
                continue

        master[player_key] = {
            'row_id': int(p['row_id']),
            'inj_section': is_inj_section,
            '_attainment': p.get('attainment'),  # only read by the draft_pick fallback
            'player_key': player_key,
            'depth': depth,
            'canonical_name': canonical_name,
            'team': abbr,
            'standard_pos': standard_pos,
            'gsis_id': gsis_id,
            'match_confidence': confidence,
            'match_source': 'gsis' if gsis_id else None,
            'madden': mp['overall'] if mp else None,
            'madden_jersey': mp['jersey'] if mp else None,
            'madden_rank': madden_rank_info['rank'] if madden_rank_info else None,
            'madden_rank_total': madden_rank_info['total'] if madden_rank_info else None,
            'madden_pos_label': madden_rank_info['pos'] if madden_rank_info else None,
        }

    # draft_year/college/years_pro/age, keyed off the gsis_id already resolved
    entry_year_by_gsis, college_by_gsis, pfr_id_by_gsis, birth_date_by_gsis = {}, {}, {}, {}
    height_by_gsis, weight_by_gsis = {}, {}
    draft_pick_by_gsis = {}
    dedup_rosters = rosters.drop_duplicates(subset='gsis_id', keep='first')
    for _, row in dedup_rosters.iterrows():
        gid = row['gsis_id']
        if not gid:
            continue
        entry_year = row.get('entry_year')
        entry_year_by_gsis[gid] = int(entry_year) if pd.notna(entry_year) else None
        dn = row.get('draft_number')  # overall pick; null for undrafted
        draft_pick_by_gsis[gid] = int(dn) if pd.notna(dn) and dn > 0 else None
        college = row.get('college')
        college_by_gsis[gid] = college if pd.notna(college) else None
        pfr_id = row.get('pfr_id')
        pfr_id_by_gsis[gid] = pfr_id if pd.notna(pfr_id) else None
        birth_date = row.get('birth_date')
        birth_date_by_gsis[gid] = birth_date if pd.notna(birth_date) else None
        height = row.get('height')
        height_by_gsis[gid] = int(height) if pd.notna(height) else None
        weight = row.get('weight')
        weight_by_gsis[gid] = int(weight) if pd.notna(weight) else None

    from season_utils import calculate_age
    draft_lookup = build_draft_pick_lookup(con)
    round_lookups = build_draft_round_lookup(con)
    draft_fallback_filled = []
    round_sources = {}
    for entry in master.values():
        gid = entry.get('gsis_id')
        # OL never has a gsis_id from our own matching (find_gsis() skips OL
        # entirely) -- recover one via an independent name+team match against
        # nflreadpy's own roster data instead, so OL can reach the same bio
        # dicts every other position already uses. Local variable only --
        # entry['gsis_id'] itself is untouched, so match_source/
        # match_confidence keep accurately reflecting OL was never primarily
        # GSIS-matched. Mirrors build_master.py's identical handling.
        if gid is None and entry['standard_pos'] == 'OL':
            gid = find_roster_gsis_for_ol(entry['canonical_name'], entry['team'], rosters)
            entry['_roster_gsis'] = gid  # private: also used by the contract join below; never exported
        entry_year = entry_year_by_gsis.get(gid) if gid else None
        entry['draft_year'] = entry_year
        entry['draft_pick'] = draft_pick_by_gsis.get(gid) if gid else None
        entry['college'] = college_by_gsis.get(gid) if gid else None
        # Clamp to 0 -- matches build_master.py's existing fix for the same
        # edge case (a player whose entry_year is the season that hasn't
        # "started" yet by get_current_season()'s Sept 1 rule shouldn't show
        # negative years of experience). build_match.py was missing this.
        entry['years_pro'] = max(0, SEASON - entry_year) if entry_year is not None else None
        if entry['draft_pick'] is None:
            fb = draft_pick_fallback(entry, draft_lookup)
            if fb:
                entry['draft_pick'] = fb[0]
                if entry['years_pro'] is None:
                    entry['years_pro'] = max(0, SEASON - fb[1])
                draft_fallback_filled.append(entry['canonical_name'])
        entry['draft_round'], src = draft_round_for(entry, gid, round_lookups)
        round_sources[src] = round_sources.get(src, 0) + 1
        birth_date = birth_date_by_gsis.get(gid) if gid else None
        entry['age'] = calculate_age(birth_date)
        entry['height'] = format_height(height_by_gsis.get(gid) if gid else None)
        entry['weight'] = weight_by_gsis.get(gid) if gid else None
        inj = injuries_by_gsis.get(gid) if gid else None
        entry['injury_status'] = inj['report_status'] if inj else None
        entry['injury_detail'] = inj['report_primary_injury'] if inj else None
        entry['penalty_count'] = penalty_counts.get(gid, 0) if gid else None

        if entry['standard_pos'] == 'QB':
            dropback = qb_dropback_stats.get(gid) if gid else None
            entry['epa_per_play'] = dropback['epa_per_play'] if dropback else None
            entry['success_rate'] = dropback['success_rate'] * 100 if dropback else None
            ngs = ngs_passing.get(gid) if gid else None
            entry['ngs_time_to_throw'] = ngs['avg_time_to_throw'] if ngs else None
            entry['cpoe'] = ngs['completion_percentage_above_expectation'] if ngs else None
            qbr_idx, _ = find_espn_qbr(entry['canonical_name'], entry['team'], qbr_df)
            entry['qbr'] = qbr_df.loc[qbr_idx, 'qbr'] if qbr_idx is not None else None
        else:
            entry['epa_per_play'] = None
            entry['success_rate'] = None
            entry['ngs_time_to_throw'] = None
            entry['cpoe'] = None
            entry['qbr'] = None

    # snap_pct: gsis->pfr_id chain first, independent name+team fuzzy match
    # against the snap-count crosswalk second (closes the OL gap)
    def snap_pct_for(pfr_id):
        if snap_shares is None or not pfr_id or pfr_id not in snap_shares.index:
            return None
        row = snap_shares.loc[pfr_id]
        candidates = [v for v in (row['offense_pct'], row['defense_pct']) if pd.notna(v)]
        return round(max(candidates) * 100, 1) if candidates else None

    pfr_id_direct = {}
    for key, entry in master.items():
        gid = entry.get('gsis_id')
        pfr_id_direct[key] = pfr_id_by_gsis.get(gid) if gid else None

    for key, entry in master.items():
        if pfr_id_direct[key] is not None:
            continue
        pfr_id, _ = find_pfr_id(entry['canonical_name'], entry['standard_pos'],
                                 entry['team'], snap_crosswalk)
        if pfr_id:
            pfr_id_direct[key] = pfr_id

    for key, entry in master.items():
        entry['snap_pct'] = snap_pct_for(pfr_id_direct[key])

    # RB/WR/TE advanced stats. Deliberately NOT in the earlier QB bio-merge
    # loop -- pfr_id_direct doesn't exist yet at that point (it's built from
    # `master` itself, then backfilled by a fuzzy-match pass, both of which
    # run after that loop finishes), so reusing it here (rather than
    # resolving pfr_id a second time via find_pfr_id) means this has to be
    # its own pass.
    for key, entry in master.items():
        gid = entry.get('gsis_id')
        pos = entry['standard_pos']

        if pos == 'RB':
            ngs_r = ngs_rushing.get(gid) if gid else None
            entry['ryoe_per_att'] = ngs_r['rush_yards_over_expected_per_att'] if ngs_r else None
            entry['box_rate'] = ngs_r['percent_attempts_gte_eight_defenders'] if ngs_r else None
            pfr_id = pfr_id_direct.get(key)
            pfr_r = pfr_rb_stats.get(pfr_id) if pfr_id else None
            entry['yac_per_att'] = pfr_r['yac_att'] if pfr_r else None
            entry['broken_tackle_rate'] = pfr_r['broken_tackle_rate'] if pfr_r else None
        else:
            entry['ryoe_per_att'] = None
            entry['box_rate'] = None
            entry['yac_per_att'] = None
            entry['broken_tackle_rate'] = None

        # target_share covers RB, WR, and TE -- the underlying source
        # already carries real values for all three, not RB-only, so this
        # one field is gated separately from the RB-only fields above.
        if pos in ('RB', 'WR', 'TE'):
            ts = target_share_by_gsis.get(gid) if gid else None
            entry['target_share'] = ts['target_share'] * 100 if ts else None
        else:
            entry['target_share'] = None

        if pos in ('WR', 'TE'):
            ngs_rec = ngs_receiving.get(gid) if gid else None
            entry['adot'] = ngs_rec['avg_intended_air_yards'] if ngs_rec else None
            entry['air_yards_share'] = ngs_rec['percent_share_of_intended_air_yards'] if ngs_rec else None
            entry['avg_separation'] = ngs_rec['avg_separation'] if ngs_rec else None
            entry['yac_above_expectation'] = ngs_rec['avg_yac_above_expectation'] if ngs_rec else None
            pfr_id = pfr_id_direct.get(key)
            pfr_r = pfr_wr_te_stats.get(pfr_id) if pfr_id else None
            entry['drop_rate'] = pfr_r['drop_rate'] if pfr_r else None
            entry['broken_tackle_rate_rec'] = pfr_r['broken_tackle_rate'] if pfr_r else None
        else:
            entry['adot'] = None
            entry['air_yards_share'] = None
            entry['avg_separation'] = None
            entry['yac_above_expectation'] = None
            entry['drop_rate'] = None
            entry['broken_tackle_rate_rec'] = None

    # Same-season volume for the frontend's offense sample-size gate; players
    # with no gsis_id or no row get nothing (never zeros).
    for entry in master.values():
        vol = adv_volume.get(entry.get('gsis_id'))
        entry['adv_volume_json'] = json.dumps(vol) if vol else None

    # Defender advanced stats. Every input for a rate is the PFR def
    # table's own season (S) -- snaps and TFL/PBU are loaded for S in
    # build_db.py, never the current SEASON's partial data. A rate whose
    # inputs can't be had for S stays null.
    DEF_POS = ('EDGE', 'DI', 'LB', 'S', 'CB')
    DEF_FIELDS = ['pressures_per100', 'sacks_per100', 'tfl_per100', 'tkl_per100',
                  'missed_tackle_rate', 'comp_pct_allowed', 'rating_allowed',
                  'yds_per_target_allowed', 'adot_allowed', 'int_pd_per_target',
                  'def_advanced_season']
    MIN_SNAPS, MIN_TARGETS, MIN_TACKLE_ATTEMPTS = 100, 10, 20
    gsis_by_pfr = {v: k for k, v in pfr_id_by_gsis.items() if v}
    for key, entry in master.items():
        for f in DEF_FIELDS:
            entry[f] = None
        pos = entry['standard_pos']
        pfr_id = pfr_id_direct.get(key)
        row = pfr_def_stats.get(pfr_id) if (pos in DEF_POS and pfr_id) else None
        if not row:
            continue
        snaps = def_snaps.get(pfr_id)
        gid = entry.get('gsis_id') or gsis_by_pfr.get(pfr_id)
        ss = def_season_stats.get(gid) if gid else None
        enough_snaps = snaps is not None and pd.notna(snaps) and snaps >= MIN_SNAPS
        entry['def_advanced_season'] = int(row['season'])

        attempts = row['comb'] + row['m_tkl']
        if pd.notna(row['m_tkl_percent']) and attempts >= MIN_TACKLE_ATTEMPTS:
            entry['missed_tackle_rate'] = row['m_tkl_percent'] * 100

        if pos in ('EDGE', 'DI') and enough_snaps:
            entry['pressures_per100'] = row['prss'] / snaps * 100
            entry['sacks_per100'] = row['sk'] / snaps * 100
        if pos in ('EDGE', 'DI', 'LB') and enough_snaps:
            if ss:
                entry['tfl_per100'] = ss['def_tackles_for_loss'] / snaps * 100
            entry['tkl_per100'] = row['comb'] / snaps * 100

        if pos in ('LB', 'S', 'CB') and pd.notna(row['tgt']) and row['tgt'] >= MIN_TARGETS:
            entry['comp_pct_allowed'] = row['cmp_percent'] * 100
            entry['rating_allowed'] = row['rat']
            entry['yds_per_target_allowed'] = row['yds_tgt']
            entry['adot_allowed'] = row['dadot']
            if pos in ('S', 'CB') and ss:
                entry['int_pd_per_target'] = (row['int'] + ss['def_pass_defended']) / row['tgt'] * 100

    # Spotrac remaining-contract fuzzy match
    # nflverse contracts carry gsis_id: join by id first, fall back to the name/pos/team match
    gsis_idx = {}
    if spotrac_df is not None and 'gsis_id' in spotrac_df.columns:
        gsis_idx = {g: i for i, g in zip(spotrac_df['row_idx'], spotrac_df['gsis_id']) if isinstance(g, str) and g}
    contract_by_ol_gsis = 0
    contract_ol_gained, contract_ol_changed = [], []
    for entry in master.values():
        row_idx = gsis_idx.get(entry.get('gsis_id'))
        # OL keep gsis_id null by design; their roster gsis (recovered above) joins the contract before the name fallback
        if row_idx is None and entry.get('_roster_gsis'):
            row_idx = gsis_idx.get(entry['_roster_gsis'])
            if row_idx is not None:
                contract_by_ol_gsis += 1
                by_name, _ = find_spotrac_contract(entry['canonical_name'], entry['standard_pos'], entry['team'], spotrac_df)
                if by_name is None:
                    contract_ol_gained.append(entry['canonical_name'])
                elif by_name != row_idx:
                    contract_ol_changed.append(entry['canonical_name'])
        if row_idx is None:
            row_idx, _ = find_spotrac_contract(
                entry['canonical_name'], entry['standard_pos'], entry['team'], spotrac_df)
        if row_idx is not None:
            row = spotrac_df.loc[row_idx]
            years_remaining = int(row['length_remaining']) if pd.notna(row['length_remaining']) else None
            cash_total = float(row['cash_total_remaining']) if pd.notna(row['cash_total_remaining']) else None
            # a Spotrac row with a blank guaranteed cell = nothing guaranteed = 0 (null is reserved for 'no Spotrac row')
            cash_guaranteed = float(row['cash_guaranteed_remaining']) if pd.notna(row['cash_guaranteed_remaining']) else 0.0
            entry['years_remaining'] = years_remaining
            entry['cash_total_remaining'] = cash_total
            entry['cash_guaranteed_remaining'] = cash_guaranteed
            entry['avg_annual_remaining'] = (
                cash_total / years_remaining
                if cash_total is not None and years_remaining else None
            )
        else:
            entry['years_remaining'] = None
            entry['cash_total_remaining'] = None
            entry['cash_guaranteed_remaining'] = None
            entry['avg_annual_remaining'] = None

    match_df = pd.DataFrame(list(master.values()))
    con.register('_tmp_match', match_df)
    con.execute("CREATE OR REPLACE TABLE player_match AS SELECT * FROM _tmp_match")
    con.unregister('_tmp_match')
    con.close()

    total = len(match_df)
    gsis_matched = match_df['gsis_id'].notna().sum()
    madden_matched = match_df['madden'].notna().sum()
    print(f"player_match: {total} players")
    print(f"GSIS matched: {gsis_matched} ({gsis_matched / total * 100:.1f}%)")
    print(f"Madden matched: {madden_matched} ({madden_matched / total * 100:.1f}%)")
    print(f"NB safeties retagged S: {len(nb_safeties)}")
    print(f"Injured-list rows dropped (no usable Madden position): {len(inj_dropped)}")
    print(f"Injured-list players kept: {int(match_df['inj_section'].sum())}")
    print(f"DEF rows resolved by label: {len(def_outcomes['label'])}, by Madden: "
          f"{len(def_outcomes['madden'])}, dropped: {len(def_outcomes['dropped'])}")
    print(f"draft_round: {int(match_df['draft_round'].notna().sum())} of {total} "
          f"(by source: {', '.join(f'{k}={v}' for k, v in sorted(round_sources.items(), key=lambda kv: str(kv[0])))})")
    print(f"Contracts joined by an OL's recovered roster gsis: {contract_by_ol_gsis}")
    print(f"  of which the name match missed: {len(contract_ol_gained)} {contract_ol_gained}")
    print(f"  of which the name match picked another row: {len(contract_ol_changed)} {contract_ol_changed}")


if __name__ == '__main__':
    build_match()
