"""Independent GitHub Actions freshness report and incident detection."""
from datetime import date, datetime, timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from zipfile import BadZipFile, ZipFile

from freshness import SOURCES, WORKFLOWS, in_offseason, now, read_json, take_snapshot

DAILY_GRACE = timedelta(hours=18)
WEEKLY_GRACE = timedelta(hours=30)
REPORT_NAME = "fieldview-freshness-report"
REVIEW_AGE_DAYS = {"nfl": 14, "nba": 7, "mlb": 7, "nhl": 7, "epl": 24, "mls": 24}


def timestamp(value):
    result = datetime.fromisoformat(value)
    if result.tzinfo is None:
        raise ValueError("Expected timezone-aware timestamp")
    return result


def validate_snapshot(value):
    if value is None:
        return
    if not isinstance(value, dict) or not re.fullmatch(r"[0-9a-f]{64}", value.get("digest", "")):
        raise ValueError("Invalid dataset digest")
    if type(value.get("record_count")) is not int or value["record_count"] < 0:
        raise ValueError("Invalid record count")
    for field in ("source_date", "change_date"):
        if value.get(field) is not None:
            date.fromisoformat(value[field])
    if value.get("season") is not None and type(value["season"]) is not int:
        raise ValueError("Invalid season")


def validate_event(event, current):
    if event["version"] != 1 or event["source"] not in SOURCES:
        raise ValueError("Unknown observation version or source")
    if not timestamp(event["started"]) <= timestamp(event["completed"]) <= current + timedelta(minutes=5):
        raise ValueError("Invalid observation timestamps")
    for snapshot in (event["before"], event["after"]):
        validate_snapshot(snapshot)
    if not isinstance(event["reasons"], list) or not all(
        isinstance(reason, str) and re.fullmatch(r"[a-zA-Z0-9 /,-]{1,100}", reason)
        for reason in event["reasons"]
    ):
        raise ValueError("Invalid observation reasons")
    return event


def fresh_state():
    return {"last_attempt": None, "last_success": None, "last_change": None,
            "failure_reason": None, "changed": None, "snapshot": None, "published": None,
            "reference_count": None}


def apply_observation(state, event, source):
    started, completed = event["started"], event["completed"]
    after, before = event["after"], event["before"]
    latest = state["last_attempt"] is None or timestamp(started) > timestamp(state["last_attempt"])
    if not event["reasons"] and after and not source.derived:
        if not state["last_success"] or timestamp(completed) > timestamp(state["last_success"]):
            state["last_success"] = completed
    if not latest:
        return
    if source.dataset.kind == "db":
        before = state["snapshot"]
    changed = (before["digest"] != after["digest"]) if before and after else None
    state.update(last_attempt=started, failure_reason=", ".join(event["reasons"]) or None, changed=changed)
    if after:
        state["snapshot"] = after
    if changed and not source.derived and source.dataset.kind != "review":
        state["last_change"] = completed
    if source.derived or source.dataset.kind == "review":
        if not state["published"] and before and before["record_count"] and source.name != "ReView roster relink":
            state["published"] = before
            state["reference_count"] = before["record_count"]


def update_published(state, actual, current, game_count):
    previous = state["published"]
    old_count = state["reference_count"]
    if previous and previous["digest"] != actual["digest"]:
        state["last_change"] = current.isoformat()
    state["published"] = actual
    if not previous or previous["season"] != actual["season"]:
        state["reference_count"] = actual["record_count"]
        return False
    # Only compare ReView totals within the same indexed season. Player totals can shrink at roster cuts.
    fraction = 1 if game_count else 0.8
    count = actual["record_count"]
    state["reference_count"] = max(count, old_count)
    return count < old_count * fraction


def evaluate(key, state, current, publication_problem=None):
    sport = key.split("-")[0]
    source = SOURCES[key]
    offseason = source.seasonal and in_offseason(sport, current)
    weekly = not (key.endswith("-review") and sport != "nfl" or key == "epl-fixtures")
    window = timedelta(days=7 if weekly else 1) + (WEEKLY_GRACE if weekly else DAILY_GRACE)
    actual = state["published"] or state["snapshot"] or {}
    latest = actual.get("source_date")
    last_attempt = state["last_attempt"]
    failure = state["failure_reason"]
    if publication_problem:
        status, detail = "FAILED", publication_problem
    elif failure:
        status, detail = "FAILED", failure
    elif last_attempt and current - timestamp(last_attempt) > window:
        status, detail = "STALE", "No source attempt within the expected polling window"
    elif offseason:
        status, detail = "OFFSEASON", "Seasonal data changes are paused"
    elif key.endswith("-review") and latest and (
        current.date() - date.fromisoformat(latest)
    ).days > REVIEW_AGE_DAYS[sport]:
        status, detail = "STALE", "Latest published game is outside the in-season freshness window"
    elif not last_attempt:
        status, detail = "UNKNOWN", "Awaiting the first instrumented refresh"
    elif state["changed"] is False:
        status, detail = "UNCHANGED", ""
    elif state["changed"]:
        status, detail = "HEALTHY", ""
    else:
        status, detail = "HEALTHY", "First usable observation, prior content change date unknown"
    changed = state["last_change"]
    if not changed and key.endswith("-review"):
        changed = actual.get("change_date")
    return {"status": status, "detail": detail, "offseason": offseason,
            "source": source.name, "expected_frequency": source.cadence,
            "attempt_max_age_hours": int(window.total_seconds() / 3600),
            "latest_source_data_date": latest, "record_count": actual.get("record_count"),
            "last_attempted_refresh": last_attempt, "last_successful_source_retrieval": state["last_success"],
            "last_actual_data_change": changed, "failure_reason": publication_problem or failure}


def schedule_check(scheduler, runs, current):
    weekday, hour, minute = scheduler
    interval = timedelta(days=1 if weekday is None else 7)
    grace = DAILY_GRACE if weekday is None else WEEKLY_GRACE
    slot = (current - grace).replace(hour=hour, minute=minute, second=0, microsecond=0)
    if weekday is not None:
        slot -= timedelta(days=(slot.weekday() - weekday) % 7)
    if slot > current - grace:
        slot -= interval
    # A dispatch never fills a scheduled slot. Delays inside the interval are attributed to that slot.
    scheduled = [run for run in runs if run["event"] == "schedule"]
    for run in scheduled:
        created = timestamp(run["created_at"])
        if slot <= created < slot + interval:
            if run["status"] == "completed" and run["conclusion"] != "success":
                return "FAILED", f"Scheduled workflow concluded {run['conclusion']}", run
            if run["status"] != "completed":
                return "STALE", "Scheduled workflow is still incomplete after grace", run
            return "HEALTHY", "", run
    return "STALE", f"Missed scheduled slot {slot:%Y-%m-%d %H:%M UTC}", None


def gh(repo, path, binary=False):
    data = subprocess.check_output(["gh", "api", f"repos/{repo}/{path}"], timeout=60)
    return data if binary else json.loads(data)


def archive(repo, artifact):
    zipped = gh(repo, f"actions/artifacts/{artifact['id']}/zip", binary=True)
    return ZipFile(BytesIO(zipped))


def artifacts(repo, branch, prefix, since, name=None):
    page = 1
    matching = []
    while True:
        query = f"actions/artifacts?per_page=100&page={page}"
        if name:
            query += f"&name={name}"
        items = gh(repo, query)["artifacts"]
        matching.extend(
            item for item in items
            if not item["expired"] and item["name"].startswith(prefix)
            and (item.get("workflow_run") or {}).get("head_branch") == branch
            and timestamp(item["created_at"]) >= since
        )
        if len(items) < 100:
            break
        page += 1
    # Artifact IDs and pagination order do not reliably reflect creation time.
    return sorted(matching, key=lambda item: timestamp(item["created_at"]), reverse=True)


def previous_report(repo, branch, current, warnings):
    for item in artifacts(repo, branch, REPORT_NAME, current - timedelta(days=90), REPORT_NAME):
        try:
            with archive(repo, item) as zipped:
                report = json.loads(zipped.read("freshness-report.json"))
            if report["version"] != 1 or not isinstance(report["state"], dict):
                raise ValueError("Invalid report")
            timestamp(report["generated_at"])
            if not isinstance(report["notified"], list) or not all(
                isinstance(item, str) for item in report["notified"]
            ):
                raise ValueError("Invalid incidents")
            return report
        except (ValueError, TypeError, KeyError, BadZipFile, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            warnings.append("An unreadable previous report was ignored")
    return {}


def load_state(report, key, warnings):
    state = fresh_state()
    if key not in report.get("state", {}):
        return state
    try:
        stored = {field: report["state"][key][field] for field in state}
        for field in ("snapshot", "published"):
            validate_snapshot(stored[field])
        for field in ("last_attempt", "last_success", "last_change"):
            if stored[field] is not None:
                timestamp(stored[field])
        if stored["reference_count"] is not None and (
            type(stored["reference_count"]) is not int or stored["reference_count"] < 0
        ):
            raise ValueError("Invalid reference count")
        if stored["published"] and stored["reference_count"] is None:
            raise ValueError("Missing reference count")
        if stored["failure_reason"] is not None and not isinstance(stored["failure_reason"], str):
            raise ValueError("Invalid failure reason")
        if stored["changed"] is not None and type(stored["changed"]) is not bool:
            raise ValueError("Invalid change flag")
        return stored
    except (ValueError, TypeError, KeyError):
        warnings.append(f"Invalid saved state for {key} was ignored")
        return state


def observations(repo, branch, since, current, warnings):
    events = []
    for item in artifacts(repo, branch, "fieldview-observations-", since):
        try:
            with archive(repo, item) as zipped:
                for filename in zipped.namelist():
                    try:
                        events.append(validate_event(json.loads(zipped.read(filename)), current))
                    except (ValueError, TypeError, KeyError):
                        warnings.append(f"Malformed source observation in artifact {item['id']}")
        except (BadZipFile, subprocess.CalledProcessError, subprocess.TimeoutExpired):
            warnings.append(f"Could not read observation artifact {item['id']}")
    return sorted(events, key=lambda event: timestamp(event["started"]))


def metadata_date(source, root):
    if source.date_meta:
        path, field = source.date_meta
        try:
            return date.fromisoformat(read_json(root / path)[field]).isoformat()
        except (ValueError, OSError, TypeError, KeyError):
            pass
    return None


def build_report(repo, branch, root, current, notify):
    warnings = []
    previous = previous_report(repo, branch, current, warnings)
    since = timestamp(previous["generated_at"]) - timedelta(days=2) if previous else current - timedelta(days=10)
    states = {key: load_state(previous, key, warnings) for key in SOURCES}
    for event in observations(repo, branch, since, current, warnings):
        key = event["source"]
        apply_observation(states[key], event, SOURCES[key])
    rows, incidents, workflows = {}, {}, {}
    for key, source in SOURCES.items():
        state = states[key]
        problem = None
        is_review = key.endswith("-review")
        if is_review or key.endswith("-master"):
            actual = take_snapshot(source.dataset, root)
            if not actual or not actual["record_count"]:
                problem = "Published dataset missing, empty or malformed"
            elif update_published(state, actual, current, is_review):
                problem = "Published game count dropped within the same season" if is_review else "Published player count dropped by more than 20%"
        elif not state["snapshot"] and source.dataset.kind != "db":
            state["snapshot"] = take_snapshot(source.dataset, root)
        row = evaluate(key, state, current, problem)
        if not row["latest_source_data_date"]:
            row["latest_source_data_date"] = metadata_date(source, root)
        rows[key] = row
        if row["status"] in {"FAILED", "STALE"}:
            # Distinct publication, retrieval and staleness incidents alert once each.
            kind = "publication" if problem else row["status"].lower()
            incidents[f"{key}/{kind}"] = row["detail"]
    for workflow, scheduler in WORKFLOWS.items():
        runs = gh(repo, f"actions/workflows/{workflow}.yml/runs?branch={branch}&event=schedule&per_page=12")["workflow_runs"]
        status, detail, run = schedule_check(scheduler, runs, current)
        workflows[workflow] = {"status": status, "detail": detail,
                               "run_url": run["html_url"] if run else None,
                               "actor": run["actor"]["login"] if run else None}
        if status != "HEALTHY":
            incidents[f"{workflow}.yml/{status.lower()}"] = detail
    # Flag unreadable observations separately from source failures.
    if warnings:
        incidents["observation-metadata"] = "Some monitoring metadata could not be loaded"
    notified = set(previous.get("notified", []))
    new_incidents = sorted(incidents.keys() - notified)
    return {"version": 1, "generated_at": current.isoformat(), "sources": rows,
            "workflows": workflows, "warnings": sorted(set(warnings)), "incidents": incidents,
            "new_incidents": new_incidents, "notify": bool(notify and new_incidents),
            "notified": sorted(incidents.keys() if notify else notified), "state": states}


def summary(report):
    def cell(value):
        return str(value).replace("|", "\\|").replace("\n", " ") if value is not None else "—"

    lines = ["# FieldView data freshness", "", f"Checked {report['generated_at']}", "",
             "## Scheduled runs", "", "| Workflow | Status | Detail | Run |", "|---|---|---|---|"]
    for name, row in report["workflows"].items():
        link = f"[Run by {row['actor']}]({row['run_url']})" if row["run_url"] else "—"
        lines.append(f"| {name} | {row['status']} | {cell(row['detail'])} | {link} |")
    lines += ["", "## Sources and published datasets", "",
              "| Sport | Source or dataset | Status | Attempt (UTC) | Successful retrieval (UTC) | Change observed (UTC) | Latest data date | Count | Expected frequency | Offseason | Detail |",
              "|---|---|---|---|---|---|---|---:|---|---|---|"]
    for key, row in sorted(report["sources"].items()):
        values = [key.split("-")[0].upper(), row["source"], row["status"],
                  row["last_attempted_refresh"], row["last_successful_source_retrieval"],
                  row["last_actual_data_change"], row["latest_source_data_date"], row["record_count"],
                  row["expected_frequency"], "Yes" if row["offseason"] else "No", row["detail"]]
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    if report["new_incidents"]:
        lines += ["", "## New incidents", ""] + [
            f"- **{key}** — {cell(report['incidents'][key])}" for key in report["new_incidents"]
        ]
    if report["warnings"]:
        lines += ["", "## Metadata warnings", ""] + [f"- {cell(warning)}" for warning in report["warnings"]]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    repo = os.environ["GITHUB_REPOSITORY"]
    branch = os.environ["GITHUB_REF_NAME"]
    enabled = os.environ["GITHUB_EVENT_NAME"] == "schedule"
    report = build_report(repo, branch, Path.cwd(), now(), enabled)
    path = Path(os.environ["RUNNER_TEMP"]) / "freshness-report.json"
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    with Path(os.environ["GITHUB_STEP_SUMMARY"]).open("a", encoding="utf-8") as handle:
        handle.write(summary(report))
