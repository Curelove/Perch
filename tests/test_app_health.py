"""Source lifecycle and rule precedence, using only a disposable local SQLite DB."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
from io import BytesIO
from itertools import product
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perch import app_sources as apps, db


class AppHealthTest(unittest.TestCase):
    def setUp(self):
        (ROOT / "data").mkdir(exist_ok=True)
        stack = ExitStack()
        self.addCleanup(stack.close)
        temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="test-health-", dir=ROOT / "data"))
        stack.enter_context(patch.dict(os.environ, {
            "PERCH_DATA_DIR": temp, "PERCH_SECRET_DIR": str(Path(temp) / "secrets"),
        }))
        self.toast = stack.enter_context(patch.object(apps.notifiers, "push_host_toast_event"))
        self.now = db.now_ts()
        stack.enter_context(patch.object(db, "now_ts", return_value=self.now))
        db.init_db()
        added = apps.create_source("模拟任务", "tasks")
        self.sid, self.key = added["source"]["id"], added["key"]

    def check_health(self, state, connected=False, error=None):
        s = apps.get_source_summary(self.sid)
        self.assertEqual(s["state"], state)
        self.assertEqual(s["last_event_at"], self.now if connected else 0)
        self.assertEqual((s["last_error"] or {}).get("code"), error)
        return s

    def event(self, event_id, **extra):
        return {"id": event_id, "type": "task_done", "ts": self.now, **extra}

    def send(self, *events):
        code, result = apps.ingest_events(self.sid, {"events": list(events)}, bearer_key=self.key)
        self.assertEqual(code, 200)
        return result

    def test_only_first_connection_can_fail(self):
        self.check_health("waiting")
        bad = self.event("bad_event", title="拒收")
        good = self.event("new_event")
        self.send(bad)
        apps.send_local_test(self.sid)
        self.check_health("error", error="unknown_field")
        self.send(good, bad)
        self.check_health("connected", True, "unknown_field")
        self.send(self.event("bad_type", type="invalid"))
        self.send()
        self.assertEqual(self.send(good)["duplicate"], ["new_event"])
        apps.send_local_test(self.sid)
        self.check_health("connected", True, "unknown_type")
        self.send(self.event("recovery"))
        self.check_health("connected", True)

    def test_same_second_rotation_preserves_history_but_requires_new_evidence(self):
        old = self.event("previous")
        self.send(old)
        code, result = apps.rotate_source_key(self.sid)
        self.assertEqual(code, 200)
        self.assertEqual(self.check_health("waiting")["unread"], 1)
        self.assertEqual(apps.ingest_events(self.sid, {"events": [old]}, bearer_key=self.key)[0], 401)
        self.key = result["key"]
        self.assertEqual(self.send(old)["duplicate"], ["previous"])
        self.check_health("error", error="bad_key")
        apps.update_source(self.sid, {"status": "paused"})
        self.send(self.event("new_test", type="test"))
        self.check_health("paused", True)
        apps.update_source(self.sid, {"status": "active"})
        self.check_health("connected", True)

    def test_ignore_keeps_only_dedup_effect_even_on_offline_fallback(self):
        apps.update_source(self.sid, {"rules": {"task_done": {"action": "ignore"}}})
        events = []
        for paused, fallback, dnd in product((False, True), repeat=3):
            apps.update_source(self.sid, {"status": "paused" if paused else "active"})
            db.update_settings({"desktop_dnd": dnd})
            event = self.event(f"ignore_{len(events)}", ts=self.now - 900, value=47, sender_notified=fallback)
            events.append(event)
            self.assertEqual(self.send(event)["accepted"], [event["id"]])
        apps.update_source(self.sid, {"status": "active", "rules": {"task_done": {"action": "toast"}}})
        db.update_settings({"desktop_dnd": False})
        self.assertEqual(self.send(*events)["duplicate"], [e["id"] for e in events])
        self.toast.assert_not_called()
        s = self.check_health("connected", True)
        self.assertEqual((s["total_count"], s["unread"], s["backlog_count"], s["backlog_notice"]), (0, 0, 0, None))
        self.assertEqual(apps.get_app_unread_total(), 0)
        self.assertEqual(apps.list_records(self.sid)[1]["records"], [])
        with closing(db.get_conn()) as conn:
            counts = conn.execute(
                "SELECT COUNT(*), COUNT(value) FROM app_events WHERE source_id=? AND delivery='ignored'",
                (self.sid,),
            ).fetchone()
        self.assertEqual(tuple(counts), (len(events), 0))

    def test_request_in_flight_cannot_report_an_error_on_next_key(self):
        for body in (b'{"events":[]}', b'{', None):
            handler = Mock(headers={"Authorization": f"Bearer {self.key}", "Content-Length": str(len(body or b""))})

            def rotate(*_):
                self.key = apps.rotate_source_key(self.sid)[1]["key"]
                return body

            if body is None:
                # Rotate between the fast precheck SELECT and bad-key UPDATE.
                with patch.object(apps, "_extract_bearer", side_effect=rotate):
                    apps.handle_http(handler, "POST", f"/api/apps/{self.sid}/events", {})
            else:
                handler.rfile.read.side_effect = rotate
                apps.handle_http(handler, "POST", f"/api/apps/{self.sid}/events", {})
            self.assertEqual(handler._send_json.call_args.kwargs["status"], 401)
            self.check_health("waiting")

    def test_malformed_requests_stop_before_mutating_sources(self):
        def rejected(method, suffix, data=b"", length=None):
            headers = {"Sec-Fetch-Site": "same-origin", "Content-Length": length or str(len(data))}
            handler = Mock(headers=headers, server=Mock(app_session=None), rfile=BytesIO(data), close_connection=False)
            apps.handle_http(handler, method, f"/api/apps/{self.sid}{suffix}", {})
            self.assertEqual(handler._send_json.call_args.kwargs["status"], 400)
            if length:
                self.assertTrue(handler.close_connection)

        rejected("PATCH", "", b'{"rules":{"task_done":{"action":[]}}}')
        rejected("POST", "/revoke", b'{"unexpected":true}')
        for suffix in ("/revoke", "/test", "/read-all", "/rotate-key", ""):
            rejected("POST" if suffix else "DELETE", suffix, length="9" * 5000)
        self.check_health("waiting")
        self.toast.assert_not_called()
        self.send(self.event("same_key"))

    def test_pending_revoke_cannot_be_undone_by_resume_or_rotation(self):
        # Hold a real write lock until the competing request attempts to write.
        # Without a transaction the latter can read "active" before that lock.
        for operation in ("resume", "rotate"):
            source_id = apps.create_source("待撤销", "tasks")["source"]["id"]
            started = Event()
            get_conn = db.get_conn

            def watched_conn(*args):
                conn = get_conn(*args)
                conn.set_trace_callback(lambda sql: started.set() if sql.startswith(("BEGIN", "UPDATE")) else None)
                return conn

            with ThreadPoolExecutor(max_workers=1) as pool, patch.object(db, "get_conn", watched_conn):
                writer = get_conn()
                try:
                    writer.execute("UPDATE app_sources SET status='revoked', key_hash='' WHERE id=?", (source_id,))
                    if operation == "resume":
                        pending = pool.submit(apps.update_source, source_id, {"status": "active"})
                    else:
                        pending = pool.submit(apps.rotate_source_key, source_id)
                    self.assertTrue(started.wait(5))
                    writer.commit()
                finally:
                    writer.close()
                self.assertEqual(pending.result()[1]["error"], "source_revoked")
            self.assertEqual(apps.get_source_summary(source_id)["state"], "revoked")


if __name__ == "__main__":
    unittest.main(verbosity=2)
