"""mls/scripts/fetch_asa_stats.py

Phase 1b (MLS): pulls American Soccer Analysis's advanced-metrics stats
via their official `itscalledsoccer` package (PyPI, MIT, maintained by
ASA themselves) rather than hitting the raw HTTP API directly -- it's a
thin, faithful wrapper (same BASE_URL) that adds real retry/backoff
(429/500/502/503/504), a day-long response cache, and pandas DataFrame
returns, for free. Confirmed no auth/key needed (empty securitySchemes
in ASA's own OpenAPI spec, and this script runs with none).

Real column names confirmed live via the actual installed package before
writing this mapping, not assumed from the earlier recon session's raw
`requests.get()` probe:
    client.get_player_xgoals(leagues="mls", season_name="2026")
returns a DataFrame with columns: player_id, team_id, general_position,
minutes_played, shots, shots_on_target, goals, xgoals, xplace,
goals_minus_xgoals, key_passes, primary_assists, xassists,
primary_assists_minus_xassists, goals_plus_primary_assists,
xgoals_plus_xassists, points_added, xpoints_added -- 797 rows for the
2026 season (confirmed live, matches the raw-API recon count exactly).

get_player_xgoals has NO player name -- only ASA's own opaque player_id
(e.g. "0Oq624oPq6"). This script also pulls client.get_players(leagues=
"mls") (3566 rows, ALL-TIME ASA history, not season-filtered -- there is
no season param on this endpoint) to resolve player_id -> player_name/
position/bio, and left-joins it onto the xgoals rows here so
mls_asa_stats.json is self-contained. Matching this data against the
ESPN roster by name happens downstream in build_mls_match.py, not here.

client.get_teams(leagues="mls") returns 31 rows, not the 32 ESPN has --
confirmed by hand this is NOT a missing-current-club problem: ASA's 31
includes one real defunct historical club (Chivas USA, folded 2014) that
was never filtered out, while the 30 real *current* clubs match ESPN's
roster exactly. ESPN's 32 is 2 higher because it includes two exhibition
entries ("MLS All-Stars", "Liga MX All-Stars") that aren't real clubs at
all. Full detail and the team-name alias map live in
build_mls_match.py, not here -- this script just writes ASA's raw team
list unmodified alongside the stats.

Run from the repo root: python mls/scripts/fetch_asa_stats.py
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, timezone

from itscalledsoccer.client import AmericanSoccerAnalysis

OUT_PATH = os.path.join("mls", "data", "mls_asa_stats.json")
META_PATH = os.path.join("mls", "data", "season_meta.json")
MIN_ROWS = 300  # a season with fewer ASA player rows has not really started (2026: 878)


def df_records(df):
    # ASA's season_name column can hold a list (per get_players) -- plain
    # to_dict("records") handles that fine, no special casing needed.
    if hasattr(df, "to_dicts"):  # newer itscalledsoccer returns polars DataFrames
        return _clean(df.to_dicts())
    return json.loads(df.to_json(orient="records"))


def _clean(rows):
    # pandas to_json turned NaN into null; do the same for polars rows
    import math
    return [{k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()} for r in rows]


def resolve_stats_season(client, today=None):
    """Latest season with >= MIN_ROWS ASA player rows, else the one before (2026-12-24, was a hardcoded 2026).
    Returns (season_name, xgoals frame) or (None, None) when no candidate is big enough."""
    today = today or date.today()
    for year in (today.year + 1, today.year, today.year - 1):
        try:
            xg = client.get_player_xgoals(leagues="mls", season_name=str(year))
        except Exception as e:
            print(f"  season {year}: fetch failed ({type(e).__name__}: {e})")
            continue
        print(f"  season {year}: {len(xg)} rows")
        if len(xg) >= MIN_ROWS:
            return str(year), xg
    return None, None


def run(client, today=None, out_path=OUT_PATH, meta_path=META_PATH):
    print("Resolving stats season (latest with >= %d ASA player rows)..." % MIN_ROWS)
    SEASON, xgoals = resolve_stats_season(client, today)
    if SEASON is None:
        print(f"GUARD: no ASA season has >= {MIN_ROWS} player rows, previous stats file kept")
        return
    print(f"Stats season: {SEASON}; columns: {list(xgoals.columns)}")

    print("Fetching get_players(leagues='mls') ...")
    try:
        players = client.get_players(leagues="mls")
    except Exception as e:
        print(f"GUARD: ASA players fetch failed ({e}), previous stats file kept")
        return
    print(f"  {len(players)} rows (all-time ASA history, not season-filtered)")

    print("Fetching get_teams(leagues='mls') ...")
    try:
        teams = client.get_teams(leagues="mls")
    except Exception as e:
        print(f"GUARD: ASA teams fetch failed ({e}), previous stats file kept")
        return
    print(f"  {len(teams)} rows")

    bio_by_id = {r["player_id"]: r for r in df_records(players)}

    stats = []
    for row in df_records(xgoals):
        bio = bio_by_id.get(row["player_id"], {})
        stats.append({
            **row,
            "player_name": bio.get("player_name"),
            "primary_broad_position": bio.get("primary_broad_position"),
            "primary_general_position": bio.get("primary_general_position"),
            "nationality": bio.get("nationality"),
            "birth_date": bio.get("birth_date"),
        })

    output = {
        "season_name": SEASON,
        "loaded_at": datetime.now(timezone.utc).isoformat(),
        "stats": stats,
        "teams": df_records(teams),
    }

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    meta = {}
    try:
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        pass
    meta["stats_season"] = int(SEASON)
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")

    unresolved = sum(1 for s in stats if s["player_name"] is None)
    print(f"\nWrote {out_path}: {len(stats)} stat rows "
          f"({unresolved} with no matching bio row in get_players)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", help="YYYY-MM-DD, simulate the clock (testing)")
    ap.add_argument("--out", default=OUT_PATH)
    ap.add_argument("--meta", default=META_PATH)
    a = ap.parse_args()
    try:
        run(AmericanSoccerAnalysis(), date.fromisoformat(a.today) if a.today else None, a.out, a.meta)
    except Exception as e:
        print(f"GUARD: ASA stats not updated, previous file kept ({type(e).__name__}: {e})")
        sys.exit(0)


if __name__ == "__main__":
    main()
