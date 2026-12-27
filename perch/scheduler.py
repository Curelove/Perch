"""Built-in background scheduler thread so Perch runs standalone in Windows Tray or Docker."""

from __future__ import annotations

import threading
import time

from perch import auth, db, notifiers, pm_engine, scanner


class BackgroundScheduler:
    def __init__(self, scan_lock: threading.Lock, tick_sec: float = 30.0):
        self._scan_lock = scan_lock
        self._tick_sec = tick_sec
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_fav_sync = 0.0
        self._last_pm_poll = 0.0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="perch-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _run_loop(self) -> None:
        # Short grace period after startup so UI loads instantaneously
        if self._stop_event.wait(8.0):
            return
        while not self._stop_event.is_set():
            try:
                settings = db.get_settings()
                if not settings.get("scheduler_paused"):
                    now = time.time()
                    do_fav_sync = (now - self._last_fav_sync) >= 900.0  # every 15 min
                    pm_interval_sec = max(60.0, float(settings.get("pm_poll_interval_min") or 2) * 60.0)
                    do_pm_poll = (now - self._last_pm_poll) >= pm_interval_sec
                    if self._scan_lock.acquire(blocking=False):
                        try:
                            res = scanner.poll_all_watching(
                                trigger="scheduler",
                                only_due=True,
                                sync_favs=do_fav_sync,
                            )
                            if do_fav_sync and not res.get("skipped"):
                                self._last_fav_sync = now
                            if do_pm_poll and auth.load_session():
                                try:
                                    pm_res = pm_engine.poll_pm_rules(trigger="scheduler")
                                    if not pm_res.get("skipped"):
                                        self._last_pm_poll = now
                                except Exception:
                                    pass
                            notifiers.flush_pending_notifications()
                        finally:
                            self._scan_lock.release()
            except Exception:
                pass
            if self._stop_event.wait(self._tick_sec):
                break
