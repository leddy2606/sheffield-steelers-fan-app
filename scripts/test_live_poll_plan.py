import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import json
from datetime import datetime, timedelta, timezone

from scripts.live_poll_plan import poll_plan
from scripts.check_match_window import match_active
from scripts.match_window_source import load_schedule, select_schedule


class LivePollPlanTests(unittest.TestCase):
    def payload(self, starts: datetime, section: str = "next_game") -> dict:
        game = {"id": "test-game", "starts_at": starts.isoformat()}
        return {section: game, "all_upcoming": [], "results": []}

    def test_too_early_does_not_consume_a_runner(self):
        now = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
        self.assertIsNone(poll_plan(self.payload(now + timedelta(minutes=91)), now))

    def test_ninety_minute_window_fits_runner_limit(self):
        now = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
        plan = poll_plan(self.payload(now + timedelta(minutes=90)), now)
        self.assertEqual(plan["wait_seconds"], 70 * 60)
        self.assertLessEqual(plan["end_epoch"] - int(now.timestamp()), 330 * 60)

    def test_live_game_dispatches_immediately(self):
        now = datetime(2026, 11, 15, 17, 0, tzinfo=timezone.utc)
        plan = poll_plan(self.payload(now - timedelta(hours=1), "live_game"), now)
        self.assertEqual(plan["wait_seconds"], 0)

    def test_recent_final_remains_in_postgame_window(self):
        now = datetime(2026, 11, 15, 19, 0, tzinfo=timezone.utc)
        game = {"id": "final", "starts_at": (now - timedelta(hours=3)).isoformat()}
        plan = poll_plan({"results": [game], "all_upcoming": []}, now)
        self.assertEqual(plan["game_id"], "final")

    def test_old_result_stops_polling(self):
        now = datetime(2026, 11, 15, 21, 0, tzinfo=timezone.utc)
        game = {"id": "old", "starts_at": (now - timedelta(hours=4, seconds=1)).isoformat()}
        self.assertIsNone(poll_plan({"results": [game], "all_upcoming": []}, now))


class PublishedScheduleTests(unittest.TestCase):
    revised_start = datetime(2027, 1, 1, 18, 0, tzinfo=timezone.utc)
    original_start = revised_start + timedelta(minutes=90)

    def payload(self, start, generated, section="next_game"):
        game = {"id": "7241-man-she", "starts_at": start.isoformat()}
        return {
            "generated_at": generated.isoformat(),
            "next_game": game if section == "next_game" else None,
            "live_game": game if section == "live_game" else None,
            "all_upcoming": [game] if section == "next_game" else [],
            "results": [game] if section == "results" else [],
        }

    def test_moved_fixture_opens_both_gates_at_correct_time(self):
        now = self.revised_start - timedelta(minutes=20)
        local = self.payload(self.original_start, now - timedelta(days=47))
        published = self.payload(self.revised_start, now - timedelta(minutes=15))
        self.assertFalse(match_active(local, now))
        selected, degraded = select_schedule(local, published, now)
        self.assertFalse(degraded)
        self.assertTrue(match_active(selected, now, degraded))
        plan = poll_plan(selected, now)
        self.assertEqual(plan["wait_seconds"], 0)
        self.assertEqual(plan["end_epoch"], int((self.revised_start + timedelta(hours=4)).timestamp()))

    def test_moved_fixture_starts_poller_within_runner_limit(self):
        now = self.revised_start - timedelta(minutes=90)
        selected, degraded = select_schedule(
            self.payload(self.original_start, now - timedelta(days=47)),
            self.payload(self.revised_start, now - timedelta(minutes=1)), now
        )
        self.assertFalse(degraded)
        plan = poll_plan(selected, now)
        self.assertEqual(plan["wait_seconds"], 70 * 60)
        self.assertLessEqual(plan["end_epoch"] - int(now.timestamp()), 330 * 60)

    def test_stale_local_fallback_covers_earlier_faceoff_but_is_bounded(self):
        now = self.revised_start - timedelta(minutes=20)
        local = self.payload(self.original_start, now - timedelta(days=47))
        selected, degraded = select_schedule(local, None, now)
        self.assertTrue(degraded)
        self.assertTrue(match_active(selected, now, degraded))
        self.assertFalse(match_active(selected, now - timedelta(seconds=1), degraded))
        self.assertFalse(match_active(selected, self.original_start + timedelta(hours=5, seconds=1), degraded))

    def test_old_or_malformed_published_cannot_override_fresh_local(self):
        now = self.revised_start - timedelta(minutes=20)
        local = self.payload(self.revised_start, now - timedelta(minutes=1))
        for published in (
            self.payload(self.original_start, now - timedelta(days=1)),
            {"generated_at": now.isoformat(), "all_upcoming": []},
            self.payload(self.original_start, now + timedelta(days=1)),
        ):
            with self.subTest(published=published):
                selected, degraded = select_schedule(local, published, now)
                self.assertFalse(degraded)
                self.assertEqual(selected, local)

    def test_network_timeout_falls_back_without_failing_gate(self):
        now = self.revised_start - timedelta(minutes=20)
        local = self.payload(self.original_start, now - timedelta(days=47))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "app-data.json"
            path.write_text(json.dumps(local), encoding="utf-8")
            with patch("scripts.match_window_source.LOCAL_PATH", path), patch(
                "scripts.match_window_source.fetch_published", side_effect=TimeoutError
            ):
                selected, degraded = load_schedule(now)
        self.assertTrue(degraded)
        self.assertTrue(match_active(selected, now, degraded))

    def test_current_final_overrides_old_upcoming_and_keeps_postgame_window(self):
        now = self.revised_start + timedelta(hours=3)
        local = self.payload(self.original_start, now - timedelta(days=47))
        published = self.payload(self.revised_start, now - timedelta(minutes=1), section="results")
        selected, degraded = select_schedule(local, published, now)
        self.assertEqual(selected["all_upcoming"], [])
        self.assertTrue(match_active(selected, now, degraded))
        self.assertTrue(poll_plan(selected, now))

    def test_published_gap_retains_known_fixture(self):
        now = self.revised_start - timedelta(minutes=20)
        local = self.payload(self.revised_start, now - timedelta(days=47))
        published = {"generated_at": now.isoformat(), "all_upcoming": [], "results": []}
        selected, degraded = select_schedule(local, published, now)
        self.assertTrue(match_active(selected, now, degraded))


if __name__ == "__main__":
    unittest.main()
