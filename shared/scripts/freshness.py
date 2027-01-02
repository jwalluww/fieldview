"""Source observations for the scheduled FieldView pipelines (standard library except DuckDB sources)."""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys


SPORTS = ("nfl", "nba", "mlb", "nhl", "epl", "mls")
TEAMS = tuple(f"nfl/data/{team}.json" for team in (
    "arz atl bal buf car chi cin cle dal den det gb hou ind jax kc lac lar lv "
    "mia min ne no nyg nyj phi pit sea sf tb ten was"
).split())
WORKFLOWS = {
    "scrape": (1, 10, 0),
    "review": (0, 13, 0),
    "review-nba": (None, 9, 0),
    "review-mlb": (None, 8, 47),
    "review-nhl": (None, 9, 23),
    "review-epl": (None, 9, 41),
    "review-mls": (None, 9, 53),
}
# Conservative recurring gaps in the competition calendars. Dates use UTC.
OFFSEASONS = {
    "nfl": ("03-01", "08-01"), "nba": ("06-25", "10-01"), "mlb": ("11-07", "03-25"),
    "nhl": ("07-01", "09-01"), "epl": ("06-01", "08-01"), "mls": ("12-20", "02-14"),
}
STAMPS = {"fetched_at", "loaded_at", "generated_at", "scraped_at", "cached_at",
          "last_changed", "standings_updated", "leaders_updated"}


@dataclass(frozen=True)
class Dataset:
    patterns: tuple[str, ...]
    key: str = ""
    kind: str = "rows"
    tables: tuple[str, ...] = ()


@dataclass(frozen=True)
class Source:
    name: str
    dataset: Dataset
    cadence: str = "weekly polling"
    seasonal: bool = False
    date_meta: tuple[str, str] | None = None
    failures: tuple[tuple[str, str], ...] = ()
    generic_guards: bool = True
    derived: bool = False
    success_marker: str | None = None


def rows(path, key=""):
    return Dataset((path,), key)


def db(sport, *tables):
    return Dataset((f"{sport}/data/fieldview.duckdb",), kind="db", tables=tables)


def review(sport):
    return Dataset((f"{sport}/data/review/*.json",), kind="review")


def master(sport):
    filename = "players_master" if sport == "nfl" else f"{sport}_players_master"
    return Dataset((f"{sport}/data/{filename}.json",), kind="master")


SOURCES = {
    "nfl-depth": Source("OurLads depth charts", Dataset(TEAMS, "depth_chart"),
                        failures=((r"^FAILED:", "One or more team depth charts failed"),)),
    "nfl-otc": Source("OverTheCap contracts", rows("nfl/data/otc_contracts_cache.json"),
                       failures=((r"^WARNING: (using cached|no contract data)", "Team contract fallback"),)),
    "nfl-stats": Source("nflverse player stats", Dataset(TEAMS, "depth_chart"), seasonal=True,
                         failures=((r"stats not published yet", "Used prior-season stats"),)),
    "nfl-madden": Source("EA Madden", rows("nfl/data/madden.json"),
                          "weekly polling, edition/iteration updates",
                          failures=((r"EA Madden fetch rejected|older than the stored iteration",
                                     "EA ratings unavailable, rejected or older than stored"),)),
    "nfl-contracts": Source("nflverse contracts", rows("nfl/data/spotrac_contracts.json")),
    "nfl-qbr": Source("ESPN QBR", rows("nfl/data/qbr.json"), seasonal=True),
    "nfl-draft": Source("Mock Draft Hero prospects", rows("nfl/data/draft_prospects.json"),
                        failures=((r"KEEPING old", "Prospect or board fetch rejected"),),
                        generic_guards=False),
    "nfl-draft-order": Source("OverTheCap draft order and rookie scale",
                              Dataset(("nfl/data/draft_order.json", "nfl/data/rookie_scale.json"),
                                      kind="bundle"),
                              failures=((r"OTC (order rejected|rookie scale not parsed|draft page unavailable|failed)",
                                         "Draft order or rookie scale used a fallback"),),
                              generic_guards=False),
    "nfl-pfn": Source("Pro Football Network grades", rows("nfl/data/draft_prospects.json"),
                      failures=((r"PFN unavailable|KEEPING old", "Grades unavailable or prospect refresh skipped"),),
                      generic_guards=False),
    "nfl-cfb": Source("EA College Football prospect ratings", rows("nfl/data/draft_prospects.json"),
                      "weekly polling, irregular card releases",
                      failures=((r"CFB unavailable|KEEPING old", "CFB cards unavailable or prospect refresh skipped"),),
                      generic_guards=False),
    "nfl-odds": Source("nflverse schedule and playoff odds",
                       Dataset(("nfl/data/review/schedule_*.json",), "games"),
                       "weekly Monday and Tuesday", seasonal=True),
    "nba-espn": Source("ESPN rosters and stats", rows("nba/data/nba_stats.json"), seasonal=True,
                       failures=((r"prev-season byathlete failed", "Prior-season ESPN stats unavailable"),)),
    "nba-bbr": Source("Basketball-Reference advanced stats",
                      rows("nba/data/bbr_advanced.json", "advanced"), seasonal=True),
    "nba-contracts": Source("Basketball-Reference contracts", rows("nba/data/contracts_nba.json", "contracts")),
    "nba-2k": Source("nba2kapi bulk or public ratings", rows("nba/data/nba_ratings_2k.json", "ratings"),
                     "weekly polling, irregular 2K ratings releases",
                     failures=((r"nba2kapi (fetch failed|pull rejected)", "Ratings fetch failed or rejected"),)),
    "nba-depth": Source("NBA depth chart spreadsheet", rows("nba/data/nba_depth_chart.json", "depth_chart")),
    "mlb-roster": Source("MLB Stats API rosters", db("mlb", "statsapi_roster")),
    "mlb-stats": Source("MLB Stats API stats", db("mlb", "statsapi_stats_hitting", "statsapi_stats_pitching"),
                        seasonal=True),
    "mlb-show": Source("MLB The Show Live cards", rows("mlb/data/show_api_live.json"),
                       "weekly polling, roster updates during game season", seasonal=True,
                       date_meta=("mlb/data/ratings_meta.json", "ratings_as_of"),
                       failures=((r"The Show API fetch failed", "The Show ratings fetch failed or rejected"),)),
    "nhl-roster": Source("NHL API rosters and stats-only players", db("nhl", "nhl_roster")),
    "nhl-stats": Source("NHL API current and prior stats",
                        db("nhl", "nhl_stats_skaters", "nhl_stats_goalies"), seasonal=True),
    "nhl-ratings": Source("nhlratings.net via ScraperAPI", db("nhl", "nhl_ratings"),
                          "weekly polling, irregular ratings releases",
                          failures=((r"^WARNING: (kept previous data|no data at all)",
                                     "One or more teams used fallback or had no ratings"),)),
    "epl-fpl": Source("Fantasy Premier League players", rows("epl/data/epl_players.json"), seasonal=True),
    "epl-fixtures": Source("Fantasy Premier League fixtures", rows("epl/data/review/fixtures.json", "fixtures"),
                           "daily polling, in-season fixtures", seasonal=True,
                           failures=((r"GUARD:.*(?:FPL fixture|season resolving)",
                                      "FPL fixture map could not be refreshed"),), generic_guards=False,
                           success_marker=r"^fixtures: "),
    "mls-roster": Source("ESPN MLS rosters", rows("mls/data/mls_roster.json", "players"),
                         failures=((r"\([1-9]\d* error\(s\)\)", "Individual athlete requests failed"),)),
    "mls-asa": Source("American Soccer Analysis stats", rows("mls/data/mls_asa_stats.json", "stats"),
                      "weekly polling, in-season stats", seasonal=True),
}
for sport in ("epl", "mls"):
    SOURCES[f"{sport}-fc"] = Source(
        "EA Sports FC", rows(f"{sport}/data/ea_fc_{sport}.json", "players"),
        "weekly polling, irregular card releases",
        failures=((r"EA FC fetch rejected", "EA FC ratings fetch rejected"),))
for sport in SPORTS:
    SOURCES[f"{sport}-master"] = Source("Published player master", master(sport), derived=True)
    SOURCES[f"{sport}-review"] = Source(
        "ESPN ReView", review(sport),
        "weekly Monday and Tuesday" if sport == "nfl" else "daily polling, game days in season",
        seasonal=True,
        failures=((r"no box score this time|WARN: leaders category", "Box score or leaders used stored data"),))
SOURCES["mls-relink"] = Source("ReView roster relink", review("mls"), derived=True)

NO_FINALS = re.compile(r"GUARD: no (?:day|week|gameweek) with a final (?:game|match);")
HTTP_STATUS = re.compile(r"\b(?:status(?: code)?\s*[:=]?\s*|HTTP(?:Error)?\s*[:=]?\s*)([45]\d\d)\b|\b([45]\d\d) (?:Client|Server) Error", re.I)


def now():
    return datetime.now(timezone.utc)


def in_offseason(sport, current):
    begin, end = OFFSEASONS[sport]
    day = current.strftime("%m-%d")
    return begin <= day < end if begin < end else day >= begin or day < end


def read_json(path):
    return json.loads(path.read_bytes())


def digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def files(dataset, root):
    return sorted({path for pattern in dataset.patterns for path in root.glob(pattern)})


def clean(value):
    # The scrapers refresh these transport and bookkeeping timestamps independently of data changes.
    return {key: item for key, item in value.items() if key not in STAMPS} if isinstance(value, dict) else value


def validate_rows(value):
    rows = value.values() if isinstance(value, dict) else value
    if not isinstance(value, (dict, list)) or not value or not all(isinstance(row, dict) and row for row in rows):
        # Depth charts store a list of player objects per position.
        if not isinstance(value, dict) or not value or not all(
            isinstance(group, list) and group and all(isinstance(row, dict) and row for row in group)
            for group in value.values()
        ):
            raise ValueError("Empty or malformed records")
    return len(value)


def review_snapshot(documents):
    index = documents.get("index.json")
    season = index["season"] if index else None
    games = {}
    dates = []
    for name, document in documents.items():
        if document.get("season") != season or not name.startswith(("day_", "week_", "gw_")):
            continue
        for game in document["games"]:
            games[str(game["id"])] = game
            event_date = game.get("kickoff") or game.get("tip") or game.get("start") or game.get("date")
            if isinstance(event_date, str) and re.match(r"^\d{4}-\d{2}-\d{2}", event_date):
                dates.append(event_date[:10])
    return len(games), max(dates, default=None), season


def view_file(dataset, path):
    payload = read_json(path)
    if dataset.kind == "rows":
        if dataset.key == "depth_chart" and isinstance(payload, list) and len(payload) == 1:
            payload = payload[0]
        records = payload[dataset.key] if dataset.key else payload
        return clean(payload), validate_rows(records)
    if dataset.kind == "master":
        count = validate_rows(payload)
        if not isinstance(payload, dict) or any(
            not isinstance(row, dict) or not row.get("player_id") or not (row.get("name") or row.get("canonical_name"))
            for row in payload.values()
        ):
            raise ValueError("Malformed player master")
        return payload, count
    if not isinstance(payload, dict) and dataset.kind != "bundle":
        raise ValueError("Expected a JSON object")
    if dataset.kind == "review":
        if path.name.startswith(("day_", "week_", "gw_")):
            if payload["games"] != [] or not payload.get("postponed"):
                validate_rows(payload["games"])
            if not all(game.get("id") for game in payload["games"]):
                raise ValueError("Missing game ID")
        elif type(payload.get("season")) is not int:
            raise ValueError("Missing season")
        elif path.name.startswith("season_") and not (payload.get("standings") or payload.get("leaders")):
            raise ValueError("Empty season report")
        elif path.name == "index.json" and not any(key in payload for key in ("days", "gws", "weeks")):
            raise ValueError("Missing game index")
    if dataset.kind == "bundle":
        records = payload["picks"] if path.name == "rookie_scale.json" else payload
        return clean(payload), validate_rows(records)
    return clean(payload), 0


def snapshot(dataset, root):
    paths = files(dataset, root)
    if not paths:
        return None
    if dataset.kind == "db":
        import duckdb

        values = []
        with duckdb.connect(str(paths[0]), read_only=True) as connection:
            for table in dataset.tables:
                count, checksum = connection.execute(f"SELECT count(*), sum(hash(t)) FROM {table} t").fetchone()
                if not count:
                    raise ValueError("Empty source table")
                values.append((table, count, checksum))
        return {"digest": digest(values), "record_count": sum(row[1] for row in values),
                "source_date": None, "season": None}
    docs = {}
    count = 0
    for path in paths:
        document, size = view_file(dataset, path)
        docs[path.name] = document
        count += size
    latest, season, change_date = None, None, None
    if dataset.kind == "review":
        docs = {name: doc for name, doc in docs.items()
                if name.startswith(("day_", "week_", "gw_", "season_", "index."))}
        count, latest, season = review_snapshot(docs)
        if "index.json" in docs:
            change_date = read_json(root / dataset.patterns[0].replace("*", "index")).get("last_changed")
    return {"digest": digest(docs), "record_count": count, "source_date": latest, "season": season, "change_date": change_date}


def take_snapshot(dataset, root):
    try:
        return snapshot(dataset, root)
    except (ValueError, OSError, TypeError, KeyError, RuntimeError) as error:
        print(f"::warning::Freshness snapshot unavailable ({type(error).__name__})")
        return None


def inspect_output(dataset, before, root):
    """Keep valid prior files if a command replaces them with unreadable or empty data."""
    invalid = False
    if dataset.kind == "db":
        return False
    for path in set(files(dataset, root)) | before.keys():
        try:
            if path in before and path.read_bytes() == before[path]:
                continue
            view_file(dataset, path)
            if dataset.kind == "review" and path in before and path.name.startswith(("day_", "week_", "gw_")):
                if not read_json(path)["games"] and json.loads(before[path])["games"]:
                    raise ValueError("Final games would be replaced with an empty day")
        except (ValueError, OSError, TypeError, KeyError):
            invalid = True
            if path in before:
                path.write_bytes(before[path])
            else:
                path.unlink(missing_ok=True)
    return invalid


def classify(source, lines, exit_code):
    reasons = set()
    if exit_code:
        reasons.add(f"Command exited {exit_code}")
    for line in lines:
        line = line.strip()
        for pattern, reason in source.failures:
            if re.search(pattern, line):
                reasons.add(reason)
        if not source.generic_guards or NO_FINALS.search(line):
            continue
        if "GUARD:" in line:
            if source.name == "ESPN ReView" and "FPL fixture" in line:
                continue  # Report the FPL request independently.
            reasons.add("Scraper guard kept previous or partial data")
    if source.success_marker and not any(re.search(source.success_marker, line.strip()) for line in lines):
        reasons.add("Source retrieval did not complete")
    if reasons:
        # Persist only fixed reason strings and HTTP numbers. Raw exceptions may contain URLs or credentials.
        codes = {next(group for group in match.groups() if group)
                 for line in lines for match in HTTP_STATUS.finditer(line)}
        if codes:
            reasons.add("HTTP " + "/".join(sorted(codes)))
    return sorted(reasons)


def prospect_snapshot(snap, players, fields):
    if fields:
        data = {p["prospect_id"]: [p.get(field) for field in fields] for p in players
                if any(p.get(field) is not None for field in fields)}
        return dict(snap, digest=digest(data), record_count=len(data))
    data = [{key: val for key, val in p.items() if not key.startswith("pfn_") and key != "cfb27_ovr"}
            for p in players]
    return dict(snap, digest=digest(data))


def observe(ids, argv, root, output):
    sources = {key: SOURCES[key] for key in ids}
    captures = {}
    prior = {}
    for source in sources.values():
        dataset = source.dataset
        if dataset in captures:
            continue
        try:
            captures[dataset] = ({path: path.read_bytes() for path in files(dataset, root)}
                                 if dataset.kind != "db" else {})
            # Ephemeral DB tables have no baseline at checkout. The report compares prior runs.
            prior[dataset] = take_snapshot(dataset, root) if dataset.kind != "db" else None
        except Exception as error:
            print(f"::warning::Could not prepare freshness observation ({type(error).__name__})")
    started = now().isoformat()
    lines = []
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    with subprocess.Popen([sys.executable, "-u", *argv], cwd=root, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            lines.append(line)
        code = process.wait()
    completed = now().isoformat()
    results = {}
    for dataset, backup in captures.items():
        try:
            invalid = inspect_output(dataset, backup, root)
            results[dataset] = (take_snapshot(dataset, root), invalid)
        except Exception as error:
            print(f"::warning::Could not inspect freshness output ({type(error).__name__})")
    for key, source in sources.items():
        try:
            after, invalid = results.get(source.dataset, (None, False))
            before = prior.get(source.dataset)
            reasons = classify(source, lines, code)
            if invalid:
                reasons.append("Empty or malformed output restored or discarded")
            if not after:
                reasons.append("No usable dataset")
            elif source.date_meta:
                path, field = source.date_meta
                try:
                    value = read_json(root / path)[field]
                    after = dict(after, source_date=datetime.fromisoformat(value).date().isoformat())
                except (ValueError, OSError, KeyError, TypeError):
                    print("::warning::Source date metadata unavailable")
            if key in {"nfl-draft", "nfl-pfn", "nfl-cfb"}:
                # The prospect export joins three independent providers. Track each provider's fields.
                fields = {"nfl-pfn": ("pfn_rank", "pfn_grade", "pfn_position_rank", "pfn_comp"),
                          "nfl-cfb": ("cfb27_ovr",)}.get(key)
                path = root / source.dataset.patterns[0]
                if after:
                    after = prospect_snapshot(after, read_json(path), fields)
                if before:
                    before = prospect_snapshot(before, json.loads(captures[source.dataset][path]), fields)
            event = {"version": 1, "source": key, "started": started, "completed": completed,
                     "before": before, "after": after, "reasons": reasons}
            output.mkdir(parents=True, exist_ok=True)
            (output / f"{key}.json").write_text(json.dumps(event), encoding="utf-8")
        except Exception as error:
            print(f"::warning::Could not write freshness observation ({type(error).__name__})")
    return code


if __name__ == "__main__":
    identifiers, *command = sys.argv[1:]
    destination = Path(os.environ.get("RUNNER_TEMP", ".")) / "fieldview-observations"
    sys.exit(observe(identifiers.split(","), command, Path.cwd(), destination))
