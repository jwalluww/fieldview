"""
nhl/scripts/scrape_roster.py

Pulls all 32 teams' rosters from the NHL API (via nhl-api-py) and loads
them into nhl/data/fieldview.duckdb as a raw unmodified table (row_id +
loaded_at) -- same convention as mlb/scripts/scrape_roster.py.

Position grouping (forwards/defensemen/goalies) confirmed live against
the docstring's claim before this was scaled up from a single-team
(TOR) test. Team list comes from the live teams.teams() call rather
than a hardcoded abbreviation list -- confirmed it returns a clean 32
even with date="now" during NHL offseason, so no explicit date param
needed there (unlike team_roster's season, which does need explicit
resolution -- see season_utils.py).

Season: uses season_utils.resolve_seasons()'s roster_season, not the
stats_season -- confirmed live that during NHL offseason the *upcoming*
season id has the fuller/more current roster (free agency signings
already reflected), while the prior season id is already going stale
(departed UFAs still listed as absent). See season_utils.py docstring.
"""
import duckdb
import pandas as pd
import time
from datetime import datetime, timezone
from nhlpy import NHLClient
from nhlpy.http_client import Endpoint
from season_utils import resolve_seasons
from scrape_stats import fetch_all_pages

DB_PATH = "nhl/data/fieldview.duckdb"


def fetch_roster(client, team_abbr, season):
    raw = client.teams.team_roster(team_abbr=team_abbr, season=season)
    loaded_at = datetime.now(timezone.utc).isoformat()
    rows = []
    for group, position_group in (
        ("forwards", "forward"),
        ("defensemen", "defenseman"),
        ("goalies", "goalie"),
    ):
        for p in raw.get(group, []):
            rows.append({
                "row_id": f"{team_abbr}_{p['id']}",
                "team_abbr": team_abbr,
                "season": season,
                "position_group": position_group,
                "player_id": p["id"],
                "first_name": p.get("firstName", {}).get("default"),
                "last_name": p.get("lastName", {}).get("default"),
                "sweater_number": p.get("sweaterNumber"),
                "position_code": p.get("positionCode"),
                "shoots_catches": p.get("shootsCatches"),
                "height_in_inches": p.get("heightInInches"),
                "weight_in_pounds": p.get("weightInPounds"),
                "birth_date": p.get("birthDate"),
                "birth_city": p.get("birthCity", {}).get("default"),
                "birth_country": p.get("birthCountry"),
                "birth_state_province": p.get("birthStateProvince", {}).get("default"),
                "roster_source": "roster",
                "loaded_at": loaded_at,
            })
    return rows


POSITION_GROUP = {"C": "forward", "L": "forward", "R": "forward", "D": "defenseman", "G": "goalie"}


def fetch_stats_only_players(client, abbrs, roster_ids, roster_season, stats_season):
    """Players who have played this season but are not on the team-roster
    endpoint right now.

    The roster endpoint lists only the CURRENT roster, so a player who is
    off it on run day (injured reserve, a healthy-scratch/AHL assignment,
    a brief waiver or transfer gap) drops out of the master for that run, and
    nhl_roster is also the base for ratings matching, so he loses his rating and his
    ReView link too. 2026-12-11: 107 of 115 regulars missing from ReView box
    scores were in this state (Zibanejad was in the master through 12-02).
    Fix: anyone with games this season in the stats endpoints whose NHL.com
    player page (landing) still names one of the 32 clubs is added, with
    roster_source 'stats'. Only while the season is in progress (roster and
    stats season equal): in the offseason the stats season is last year's, and
    this would resurrect departed players. Any failure returns [] (the roster rows
    stand), so this can never make a run worse than before."""
    if roster_season != stats_season:
        print(f"stats-only players: skipped (offseason, roster_season {roster_season} != stats_season {stats_season})")
        return []
    try:
        played = {}
        for fn in (client.stats.skater_stats_summary, client.stats.goalie_stats_summary):
            for r in fetch_all_pages(fn, start_season=stats_season, end_season=stats_season):
                if (r.get("gamesPlayed") or 0) >= 1:
                    played[int(r["playerId"])] = r
        if len(played) < 500:
            raise RuntimeError(f"only {len(played)} players with games in the stats endpoints")
        extra = sorted(pid for pid in played if pid not in roster_ids)
        rows, off_club = [], []
        loaded_at = datetime.now(timezone.utc).isoformat()
        for pid in extra:
            d = client.players.client.get(endpoint=Endpoint.API_WEB_V1, resource=f"player/{pid}/landing").json()
            time.sleep(0.2)
            team = d.get("currentTeamAbbrev")
            group = POSITION_GROUP.get(d.get("position"))
            if team not in abbrs or group is None:
                off_club.append((played[pid].get("skaterFullName") or played[pid].get("goalieFullName"), team))
                continue
            rows.append({
                "row_id": f"{team}_{pid}",
                "team_abbr": team,
                "season": roster_season,
                "position_group": group,
                "player_id": pid,
                "first_name": d.get("firstName", {}).get("default"),
                "last_name": d.get("lastName", {}).get("default"),
                "sweater_number": d.get("sweaterNumber"),
                "position_code": d.get("position"),
                "shoots_catches": d.get("shootsCatches"),
                "height_in_inches": d.get("heightInInches"),
                "weight_in_pounds": d.get("weightInPounds"),
                "birth_date": d.get("birthDate"),
                "birth_city": d.get("birthCity", {}).get("default"),
                "birth_country": d.get("birthCountry"),
                "birth_state_province": d.get("birthStateProvince", {}).get("default"),
                "roster_source": "stats",
                "loaded_at": loaded_at,
            })
        print(f"stats-only players: {len(played)} with games, {len(extra)} not on the roster endpoint, "
              f"{len(rows)} added, {len(off_club)} left out (no NHL club on NHL.com: {off_club})")
        return rows
    except Exception as e:
        print(f"GUARD: stats-only players not added ({e}); roster endpoint rows only.")
        return []


if __name__ == "__main__":
    client = NHLClient()
    roster_season, stats_season = resolve_seasons(client)
    print(f"roster_season={roster_season}  stats_season={stats_season}")

    teams = client.teams.teams()
    abbrs = sorted(t["abbr"] for t in teams)
    print(f"teams.teams(): {len(abbrs)} teams")

    all_rows = []
    for abbr in abbrs:
        rows = fetch_roster(client, abbr, roster_season)
        all_rows.extend(rows)
        print(f"  {abbr}: {len(rows)} roster rows")
        time.sleep(0.3)

    extra_rows = fetch_stats_only_players(client, set(abbrs), {r["player_id"] for r in all_rows},
                                          roster_season, stats_season)
    all_rows.extend(extra_rows)
    roster_df = pd.DataFrame(all_rows)

    conn = duckdb.connect(DB_PATH)
    conn.execute("CREATE OR REPLACE TABLE nhl_roster AS SELECT * FROM roster_df")
    conn.close()

    by_group = roster_df["position_group"].value_counts().to_dict()
    missing_sweater = roster_df["sweater_number"].isna().sum()
    print(f"nhl_roster: {len(roster_df)} rows loaded (32 teams, season {roster_season})")
    print(f"  by position_group: {by_group}")
    print(f"  missing sweater_number: {missing_sweater} / {len(roster_df)}")
