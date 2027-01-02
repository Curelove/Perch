"""Offline regression tests for the shared desktop cursor and isolated app cards."""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perch import app_sources, db, notifiers


class CardQueueTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir=ROOT, prefix="test-card-queue-")
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "perch.db"
        env = patch.dict(os.environ, PERCH_DATA_DIR=str(root), PERCH_SECRET_DIR=str(root / "secrets"))
        env.start()
        self.addCleanup(env.stop)
        queues = patch.multiple(
            notifiers,
            _HOST_EVENTS=deque(maxlen=notifiers._HOST_EVENTS.maxlen),
            _HOST_APP_EVENTS=deque(maxlen=notifiers._HOST_APP_EVENTS.maxlen),
            _HOST_EVENT_SEQ=0,
        )
        queues.start()
        self.addCleanup(queues.stop)
        db.init_db(self.path)

    def push(self, category: str) -> dict:
        return notifiers.push_host_toast_event("sample", "body", category=category, db_path=self.path)

    def test_app_burst_preserves_video_pm_and_durable_records(self) -> None:
        source = app_sources.create_source("Synthetic", "tasks", db_path=self.path)
        source_id = source["source"]["id"]
        video = self.push("video")
        pm = self.push("pm")
        for i in range(70):
            event_id = f"burst_{i:03d}"
            status, result = app_sources.ingest_events(
                source_id, {"events": [{"type": "task_done", "id": event_id, "ts": db.now_ts()}]},
                bearer_key=source["key"], db_path=self.path,
            )
            self.assertEqual(status, 200)
            self.assertEqual(result["accepted"], [event_id])

        cards, latest = notifiers.pop_host_events_since()
        self.assertEqual(latest, 72)
        self.assertEqual(cards[:2], [video, pm])
        self.assertEqual([c["seq"] for c in cards[2:]], [70, 71, 72])
        self.assertTrue(all(c["category"] == "app" and not c.get("bypass_dnd") for c in cards[2:]))
        self.assertEqual(app_sources.get_app_unread_total(self.path), 70)
        self.assertEqual(len(app_sources.list_records(source_id, db_path=self.path)[1]["records"]), 70)
        self.assertEqual(notifiers.pop_host_events_since(latest), ([], latest))

    def test_interleaved_writers_keep_all_60_legacy_slots_and_one_cursor(self) -> None:
        kinds = ["video", "app", "pm", "app", "test", "app"] * 21
        with patch.object(db, "get_settings", return_value=db.DEFAULT_SETTINGS):
            with ThreadPoolExecutor(max_workers=6) as pool:
                sent = sorted(pool.map(self.push, kinds), key=lambda c: c["seq"])
        self.assertEqual([c["seq"] for c in sent], list(range(1, len(kinds) + 1)))
        expected = [c for c in sent if c["category"] != "app"][-60:]
        expected += [c for c in sent if c["category"] == "app"][-3:]
        expected.sort(key=lambda c: c["seq"])
        for after in (0, 37, len(kinds) - 1, len(kinds)):
            cards, latest = notifiers.pop_host_events_since(after)
            self.assertEqual(latest, len(kinds))
            self.assertEqual(cards, [c for c in expected if c["seq"] > after])

    def test_dnd_enabled_between_commit_and_enqueue_only_allows_test(self) -> None:
        source = app_sources.create_source("Synthetic", "tasks", db_path=self.path)
        # DND is off at ingestion. Simulate it switching on before dispatch for
        # both single and merged cards, and verify no extra settings round trips.
        with patch.object(db, "get_settings", return_value={"desktop_dnd": True}) as settings:
            for n in (1, 3):
                events = [{"id": f"event_{n}_{i}", "type": "task_done", "ts": db.now_ts()} for i in range(n)]
                events.append({"id": f"trial_{n}_0", "type": "test", "ts": db.now_ts()})
                status, result = app_sources.ingest_events(
                    source["source"]["id"], {"events": events}, bearer_key=source["key"], db_path=self.path,
                )
                self.assertEqual(status, 200)
                self.assertEqual(len(result["accepted"]), n + 1)
            self.assertEqual(settings.call_count, 4)
        cards, latest = notifiers.pop_host_events_since()
        self.assertEqual(latest, 2)
        self.assertEqual(len(cards), 2)
        self.assertTrue(all(c.get("bypass_dnd") is True for c in cards))
        self.assertEqual(app_sources.get_app_unread_total(self.path), 4)


if __name__ == "__main__":
    unittest.main()
