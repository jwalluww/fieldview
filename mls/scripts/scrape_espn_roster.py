"""mls/scripts/scrape_espn_roster.py

Phase 1a (MLS): ESPN's "core" API (sports.core.api.espn.com) is the only
usable ESPN host for this project -- site.api.espn.com returns a real
Akamai 403 for this whole machine's egress IP, confirmed network-level
(hit an NFL endpoint too), not soccer-specific. See PitchView recon.

No bulk full-object athlete endpoint exists anywhere on the core API
(re-confirmed live before writing this script, not assumed from the
earlier recon session): `.../seasons/2026/athletes?limit=1000` and the
plain `.../leagues/usa.1/athletes?limit=1000` variant both return real
counts (1057 total, pageCount=2 at limit=1000) but `items[]` are
`{"$ref": ...}` pointers only, same as the team list
(`.../seasons/2026/teams?limit=1000`, 32 real teams, also ref-only).
So this script does two bulk ref-list pulls (teams, 32; athletes, 1057
across 2 pages) up front, then loops individual detail calls.

Confirmed safe at full 1057-call scale in the recon session (all 200,
zero errors, ~0.07s/call, no throttling) -- no retry/backoff here by
design, matching that finding. Per-call try/except logging instead, so
one bad athlete id doesn't kill an otherwise-clean run.

Real field names confirmed live against a fresh pull before writing this
mapping (Lionel Messi, athlete 45843, and Chicago Fire FC, team 182):
  - Name: `fullName` (e.g. "Lionel Messi"), plus `firstName`/`lastName`/
    `displayName`/`shortName` variants -- fullName kept as the primary
    name field, matching sofifa's `name` field and FPL's constructed
    first+second name in the other two sports' pipelines.
  - `jersey` is a plain string/int field directly on the athlete object
    (not nested), e.g. "10" for Messi.
  - `position` is INLINE on the athlete detail response, not a $ref --
    `{id, name, displayName, abbreviation, leaf}` (e.g. "Forward"/"F"),
    same coarse (non-leaf) granularity confirmed in the original recon.
    No extra call needed for this field.
  - `team` IS a bare `$ref` with no inline name -- resolved here via a
    one-time `team_id -> {name, abbreviation}` lookup built from the 32
    real team-detail calls, extracting the id from the athlete's own
    team $ref URL.
  - `status` (`{id, name, type, abbreviation}`, e.g. "Active") and the
    top-level `active` boolean are both captured raw and NOT filtered
    out by this script -- population filtering (e.g. dropping inactive/
    practice-squad players) is a build_mls_match.py decision, reported
    on separately rather than silently applied here.
  - `height`/`weight` ARE present here (inches/lbs), unlike FPL, which
    had neither for EPL -- a real difference between the two leagues'
    sources worth keeping, not normalizing away.

Run from the repo root: python mls/scripts/scrape_espn_roster.py
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone

import requests

BASE = "https://sports.core.api.espn.com/v2/sports/soccer/leagues/usa.1"
OUT_PATH = os.path.join("mls", "data", "mls_roster.json")
META_PATH = os.path.join("mls", "data", "season_meta.json")
SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/soccer/usa.1/scoreboard"

# Season resolution + keep-old guards (2026-12-24)
MIN_TEAMS = 30
MIN_ATHLETES = 700
MAX_ATHLETE_ERROR_RATE = 0.02

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
}

REF_ID_RE = re.compile(r"/(\d+)(?:\?|$)")


def get_json(session, url, params=None):
    resp = session.get(url, headers=HEADERS, params=params, timeout=20)
    resp.raise_for_status()
    return resp.json()


def fetch_all_refs(session, url, params=None):
    """Follows ESPN core API's {count, pageCount, items[{$ref}]} paging
    shape -- used for both the team list and the athlete list, which
    share this exact structure (confirmed live on both)."""
    params = dict(params or {})
    refs = []
    page = 1
    while True:
        params["page"] = page
        data = get_json(session, url, params=params)
        items = data.get("items", [])
        if not items:
            break
        refs.extend(item["$ref"] for item in items)
        if page >= data.get("pageCount", page):
            break
        page += 1
    return refs


def ref_id(ref_url):
    m = REF_ID_RE.search(ref_url.split("?")[0])
    return m.group(1) if m else None


class Guard(Exception):
    """A failed or implausible pull: keep the previous roster file, exit 0."""


def season_counts(session, year):
    """(teams, athletes, start_date) ESPN lists for a season; (0, 0, None) if the season does not exist."""
    try:
        teams = get_json(session, f"{BASE}/seasons/{year}/teams", params={"limit": 1000}).get("count", 0)
        athletes = get_json(session, f"{BASE}/seasons/{year}/athletes", params={"limit": 1}).get("count", 0)
        start = (get_json(session, f"{BASE}/seasons/{year}").get("startDate") or "")[:10] or None
    except requests.RequestException:
        return 0, 0, None
    return teams, athletes, start


def season_has_remaining_matches(session, year, today):
    """True if ESPN still lists an unplayed match of season `year` from this month through December.
    Raises on a fetch failure (the caller treats 'unknown' as 'not finished')."""
    months = []
    y, m = today.year, today.month
    while y < year or (y == year and m <= 12):
        months.append(f"{y}{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    for ym in months:
        data = get_json(session, SCOREBOARD, params={"dates": ym, "limit": 1000})
        for ev in data.get("events", []):
            if (ev.get("season") or {}).get("year") == year and ev["status"]["type"]["state"] != "post":
                return True
    return False


def resolve_roster_season(session, today=None):
    """Latest ESPN MLS season with >= 30 teams and >= 700 athletes that has started or whose predecessor
    has no matches left (MLS Cup played). Returns (year, reason)."""
    today = today or date.today()
    for year in (today.year + 1, today.year, today.year - 1):
        teams, athletes, start = season_counts(session, year)
        print(f"  season {year}: {teams} teams, {athletes} athletes, starts {start}")
        if teams < MIN_TEAMS or athletes < MIN_ATHLETES:
            continue
        if start and start <= today.isoformat():
            return year, f"{year} has started ({start})"
        try:
            if not season_has_remaining_matches(session, year - 1, today):
                return year, f"{year - 1} has no matches left (MLS Cup played)"
            print(f"  season {year}: {year - 1} still has matches to play, not yet")
        except (requests.RequestException, KeyError, ValueError) as e:
            print(f"  season {year}: could not check {year - 1}'s schedule ({e}), not yet")
    raise Guard("no ESPN season with >= 30 teams and >= 700 athletes is current")


STRAY_TEAM_IDS = {"359"}  # Arsenal's EPL squad leaking into usa.1 (excluded in build_mls_match.py, no fallback)


def review_last_teams():
    """ESPN athlete id -> team code of the latest stored ReView match whose lineup (starters or subs) he appears in."""
    import glob
    last = {}
    for path in sorted(glob.glob(os.path.join("mls", "data", "review", "day_*.json")), reverse=True):
        try:
            with open(path, encoding="utf-8") as f:
                day = json.load(f)
        except Exception:
            continue
        for g in reversed(day.get("games", [])):
            for side in ("home", "away"):
                lu = (g.get("lineups") or {}).get(side) or {}
                for row in (lu.get("starters") or []) + (lu.get("subs") or []):
                    last.setdefault(str(row.get("id")), g[side]["team"])
    return last


def build_team_lookup(session, year):
    print("Fetching team list...")
    team_refs = fetch_all_refs(session, f"{BASE}/seasons/{year}/teams", params={"limit": 1000})
    print(f"  {len(team_refs)} teams")

    lookup = {}
    for ref in team_refs:
        tid = ref_id(ref)
        try:
            team = get_json(session, ref)
        except Exception as e:
            raise Guard(f"team {tid} failed: {e}")
        lookup[tid] = {
            "team_id": tid,
            "team_name": team.get("name"),
            "team_abbreviation": team.get("abbreviation"),
            "team_short_name": team.get("shortDisplayName"),
        }
    print(f"  resolved {len(lookup)}/{len(team_refs)} team details")
    if len(lookup) < MIN_TEAMS:
        raise Guard(f"only {len(lookup)} teams (< {MIN_TEAMS})")
    return lookup


def build_athlete_record(athlete, team_lookup):
    team_ref = (athlete.get("team") or {}).get("$ref")
    team_id = ref_id(team_ref) if team_ref else None
    team_info = team_lookup.get(team_id, {})
    position = athlete.get("position") or {}
    status = athlete.get("status") or {}

    return {
        "athlete_id": str(athlete["id"]),
        "full_name": athlete.get("fullName"),
        "first_name": athlete.get("firstName"),
        "last_name": athlete.get("lastName"),
        "display_name": athlete.get("displayName"),
        "short_name": athlete.get("shortName"),
        "jersey": athlete.get("jersey"),
        "age": athlete.get("age"),
        "date_of_birth": athlete.get("dateOfBirth"),
        "height": athlete.get("height"),
        "weight": athlete.get("weight"),
        "citizenship": athlete.get("citizenship"),
        "position": position.get("name"),
        "position_abbreviation": position.get("abbreviation"),
        "position_id": position.get("id"),
        "team_id": team_id,
        "team_name": team_info.get("team_name"),
        "team_abbreviation": team_info.get("team_abbreviation"),
        "status": status.get("name"),
        "active": athlete.get("active"),
    }


def run(session, today=None, out_path=OUT_PATH, meta_path=META_PATH):
    print("Resolving roster season...")
    year, reason = resolve_roster_season(session, today)
    print(f"Roster season: {year} ({reason})")

    team_lookup = build_team_lookup(session, year)

    print("\nFetching bulk athlete id list...")
    athlete_refs = fetch_all_refs(session, f"{BASE}/seasons/{year}/athletes", params={"limit": 1000})
    print(f"  {len(athlete_refs)} athletes")
    if len(athlete_refs) < MIN_ATHLETES:
        raise Guard(f"only {len(athlete_refs)} athletes (< {MIN_ATHLETES})")

    roster = {}
    errors = []
    t0 = time.time()
    for i, ref in enumerate(athlete_refs):
        aid = ref_id(ref)
        try:
            athlete = get_json(session, ref)
            roster[aid] = build_athlete_record(athlete, team_lookup)
        except Exception as e:
            errors.append((aid, str(e)))
            print(f"  ERROR fetching athlete {aid}: {e}")
        if (i + 1) % 200 == 0:
            print(f"  {i + 1}/{len(athlete_refs)} done in {time.time() - t0:.1f}s")

    # ESPN points All-Star-game selections (an All-Stars / LMX squad, not one of the season's clubs) at that squad.
    # Club fallback chain: (1) the previous roster file, (2) ESPN's previous-season roster entry, (3) the team he last
    # played for in a stored ReView lineup. Anyone left with no club is excluded later (build_mls_match.load_roster()).
    try:
        with open(out_path, encoding="utf-8") as f:
            prev = json.load(f).get("players", {})
    except Exception:
        prev = {}
    by_abbr = {t["team_abbreviation"]: t for t in team_lookup.values()}
    last_team = None
    for aid, rec in roster.items():
        if rec["team_id"] in team_lookup or rec["team_id"] in STRAY_TEAM_IDS:
            continue
        club, source = None, None
        old = prev.get(aid) or {}
        if old.get("team_id") in team_lookup:
            club, source = team_lookup[old["team_id"]], "previous roster file"
        if club is None:
            try:
                ath = get_json(session, f"{BASE}/seasons/{year - 1}/athletes/{aid}")
                tid = ref_id(((ath.get("team") or {}).get("$ref")) or "")
                if tid in team_lookup:
                    club, source = team_lookup[tid], f"ESPN {year - 1} roster"
            except Exception:
                pass
        if club is None:
            if last_team is None:
                last_team = review_last_teams()
            code = last_team.get(aid)
            if code in by_abbr:
                club, source = by_abbr[code], "last stored ReView lineup"
        if club is None:
            print(f"  NO CLUB for {rec['full_name']} ({aid}, team {rec['team_id']}): left without one, excluded downstream")
            continue
        rec.update(team_id=club["team_id"], team_name=club["team_name"], team_abbreviation=club["team_abbreviation"])
        print(f"  club fallback: {rec['full_name']} ({aid}) -> {club['team_name']} via {source}")

    print(f"\nFetched {len(roster)}/{len(athlete_refs)} athletes in {time.time() - t0:.1f}s "
          f"({len(errors)} error(s))")
    if len(roster) < MIN_ATHLETES or len(errors) > MAX_ATHLETE_ERROR_RATE * len(athlete_refs):
        raise Guard(f"{len(roster)} athletes parsed, {len(errors)} errors")

    output = {
        "season": year,
        "season_reason": reason,
        "loaded_at": datetime.now(timezone.utc).isoformat(),
        "players": roster,
        "errors": errors,
    }
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    update_meta(meta_path, roster_season=year)
    print(f"Wrote {out_path}: {len(roster)} players")


def update_meta(path, **kw):
    """Merge keys into mls/data/season_meta.json (roster_season / stats_season; shared with fetch_asa_stats.py)."""
    meta = {}
    try:
        with open(path, encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:
        pass
    meta.update(kw)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--today", help="YYYY-MM-DD, simulate the clock (testing)")
    ap.add_argument("--out", default=OUT_PATH)
    ap.add_argument("--meta", default=META_PATH)
    a = ap.parse_args()
    today = date.fromisoformat(a.today) if a.today else None
    try:
        run(requests.Session(), today, a.out, a.meta)
    except (Guard, requests.RequestException, ValueError, KeyError) as e:
        print(f"GUARD: roster not updated, previous file kept ({type(e).__name__}: {e})")
        sys.exit(0)


if __name__ == "__main__":
    main()
