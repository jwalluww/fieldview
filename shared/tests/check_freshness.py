"""Regression tests for Actions freshness observations and reporting."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from check_freshness import (apply_observation, artifacts, build_report, evaluate, fresh_state, load_state,
                             schedule_check, update_published, validate_event)
from freshness import SOURCES, classify, observe, snapshot


AS_OF = datetime(2027, 1, 2, 16, 37, tzinfo=timezone.utc)


def observation(key, before=None, after=None, reasons=(), at=AS_OF):
    return {"version": 1, "source": key, "started": at.isoformat(),
            "completed": (at + timedelta(seconds=1)).isoformat(),
            "before": before, "after": after, "reasons": list(reasons)}


def data_snapshot(fingerprint="a", count=100, source_date=None, season=None):
    return {"digest": fingerprint * 64, "record_count": count, "source_date": source_date, "season": season}


class FreshnessTests(unittest.TestCase):
    def test_real_published_snapshots(self):
        root = Path(__file__).resolve().parents[2]
        for key, source in SOURCES.items():
            if key.endswith(("-master", "-review")):
                with self.subTest(key=key):
                    result = snapshot(source.dataset, root)
                    self.assertGreater(result["record_count"], 0)
                    if key.endswith("-review"):
                        self.assertIsNotNone(result["source_date"])

    def test_success_and_unchanged(self):
        key = "nba-2k"
        state = fresh_state()
        apply_observation(state, observation(key, data_snapshot(), data_snapshot("b")), SOURCES[key])
        first = evaluate(key, state, AS_OF)
        self.assertEqual(first["status"], "HEALTHY")
        later = AS_OF + timedelta(days=7)
        apply_observation(state, observation(key, data_snapshot("b"), data_snapshot("b"), at=later), SOURCES[key])
        second = evaluate(key, state, later)
        self.assertEqual(second["status"], "UNCHANGED")
        self.assertEqual(first["last_actual_data_change"], second["last_actual_data_change"])
        self.assertNotEqual(first["last_successful_source_retrieval"], second["last_successful_source_retrieval"])

    def test_masked_api_failure_and_offseason(self):
        key = "mlb-show"
        source = SOURCES[key]
        lines = ["The Show API fetch failed: 403 Client Error for URL https://example.test/?key=secret",
                 "Keeping the existing snapshot (ratings_as_of is unchanged)."]
        reasons = classify(source, lines, 0)
        self.assertIn("HTTP 403", reasons)
        self.assertNotIn("secret", str(reasons))
        state = fresh_state()
        initial = data_snapshot(source_date="2026-11-06")
        apply_observation(state, observation(key, initial, initial), source)
        self.assertEqual(evaluate(key, state, AS_OF)["status"], "OFFSEASON")
        later = AS_OF + timedelta(days=7)
        apply_observation(state, observation(key, initial, initial, reasons, later), source)
        result = evaluate(key, state, later)
        self.assertEqual(result["status"], "FAILED")
        self.assertTrue(result["offseason"])
        self.assertLess(result["last_successful_source_retrieval"], result["last_attempted_refresh"])
        self.assertEqual(result["latest_source_data_date"], "2026-11-06")

    def test_expected_idle_and_successful_fallback(self):
        self.assertEqual(classify(SOURCES["mlb-review"], ["GUARD: no day with a final game; no day files written"], 0), [])
        self.assertEqual(classify(SOURCES["nba-2k"], ["Bulk fetch failed or key rejected -- falling back",
                                                     "Fetched 659 public cards"], 0), [])
        self.assertTrue(classify(SOURCES["epl-fixtures"], ["ESPN failed before the fixtures call"], 0))

    def test_stale_source_and_stale_games_after_success(self):
        key = "nba-review"
        source = SOURCES[key]
        state = fresh_state()
        older_games = data_snapshot(source_date="2026-12-15")
        apply_observation(state, observation(key, older_games, older_games), source)
        self.assertEqual(evaluate(key, state, AS_OF)["status"], "STALE")
        self.assertEqual(evaluate(key, state, AS_OF + timedelta(days=3))["detail"],
                         "No source attempt within the expected polling window")
        self.assertEqual(evaluate("nba-2k", fresh_state(), AS_OF)["status"], "UNKNOWN")

    def test_schedule_dispatch_does_not_mask_a_missed_schedule(self):
        daily = (None, 9, 0)
        run = {"created_at": "2027-01-01T16:00:00Z", "status": "completed", "conclusion": "success",
               "event": "workflow_dispatch"}
        self.assertEqual(schedule_check(daily, [run], AS_OF)[0], "STALE")
        run["event"] = "schedule"
        self.assertEqual(schedule_check(daily, [run], AS_OF)[0], "HEALTHY")
        run["conclusion"] = "failure"
        self.assertEqual(schedule_check(daily, [run], AS_OF)[0], "FAILED")
        self.assertEqual(schedule_check((1, 10, 0), [], AS_OF)[0], "STALE")

    def test_counts_and_season_rollover(self):
        state = fresh_state()
        self.assertFalse(update_published(state, data_snapshot(), AS_OF, False))
        self.assertTrue(update_published(state, data_snapshot("b", 79), AS_OF, False))
        self.assertTrue(update_published(state, data_snapshot("b", 79), AS_OF, False))
        self.assertFalse(update_published(state, data_snapshot("c", 80), AS_OF, False))
        games = fresh_state()
        self.assertFalse(update_published(games, data_snapshot(season=2026), AS_OF, True))
        self.assertTrue(update_published(games, data_snapshot("b", 99, season=2026), AS_OF, True))
        self.assertFalse(update_published(games, data_snapshot("c", 4, season=2027), AS_OF, True))

    def test_invalid_metadata_is_rejected(self):
        key = "nba-master"
        malformed = observation(key, None, data_snapshot())
        malformed["after"]["record_count"] = "100"
        with self.assertRaises(ValueError):
            validate_event(malformed, AS_OF)
        warnings = []
        self.assertEqual(load_state({"state": {key: {"last_attempt": "invalid"}}}, key, warnings), fresh_state())
        self.assertTrue(warnings)

    def test_out_of_order_parallel_refreshes(self):
        key = "nfl-review"
        source = SOURCES[key]
        state = fresh_state()
        earlier = AS_OF - timedelta(minutes=15)
        original = data_snapshot()
        later_failure = observation(key, original, original, ["Command exited 1"])
        earlier_success = observation(key, original, data_snapshot("b"), at=earlier)
        for event in (later_failure, earlier_success, later_failure):
            apply_observation(state, event, source)
        self.assertEqual(state["last_attempt"], later_failure["started"])
        self.assertEqual(state["last_success"], earlier_success["completed"])
        self.assertEqual(state["failure_reason"], "Command exited 1")

    def test_observer_restores_malformed_output_without_changing_command_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "nba/data/nba_players_master.json"
            target.parent.mkdir(parents=True)
            payload = {"1": {"player_id": 1, "name": "Example"}}
            target.write_text(json.dumps(payload), encoding="utf-8")
            output = root / "observation"
            code = observe(["nba-master"], ["-c", f"open({str(target)!r}, 'w').write('[]')"], root, output)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(target.read_bytes()), payload)
            event = validate_event(json.loads((output / "nba-master.json").read_bytes()), datetime.now(timezone.utc))
            self.assertIn("Empty or malformed output restored or discarded", event["reasons"])

    def test_artifacts_are_sorted_by_creation_time_across_pages(self):
        def artifact(number, created):
            return {"id": number, "name": "fieldview-freshness-report", "expired": False,
                    "workflow_run": {"head_branch": "main"}, "created_at": created.isoformat()}

        outside_window = artifact(99, AS_OF - timedelta(days=5))
        previous = artifact(100, AS_OF - timedelta(hours=2))
        newest = artifact(2, AS_OF - timedelta(hours=1))
        pages = [{"artifacts": [previous, *([outside_window] * 99)]}, {"artifacts": [newest]}]
        with patch("check_freshness.gh", side_effect=pages):
            self.assertEqual(artifacts("owner/repo", "main", "fieldview-", AS_OF - timedelta(days=2)),
                             [newest, previous])

    def test_report_deduplicates_active_incidents_and_manual_run_does_not_notify(self):
        root = Path(__file__).resolve().parents[2]
        with (
            patch("check_freshness.previous_report", return_value={}) as previous,
            patch("check_freshness.observations", return_value=[]),
            patch("check_freshness.gh", return_value={"workflow_runs": []}),
        ):
            dry = build_report("owner/repo", "main", root, AS_OF, False)
            self.assertFalse(dry["notify"])
            self.assertEqual(dry["notified"], [])
            scheduled = build_report("owner/repo", "main", root, AS_OF, True)
            self.assertTrue(scheduled["notify"])
            previous.return_value = scheduled
            repeated = build_report("owner/repo", "main", root, AS_OF, True)
            self.assertFalse(repeated["notify"])
            self.assertEqual(repeated["incidents"], scheduled["incidents"])


if __name__ == "__main__":
    unittest.main()
