"""Comprehensive isolated HTTP & DB acceptance tests for Perch local app sources (pure stdlib).

Covers SPEC §8 cases 1-10 plus state machine, backlog_notice/ack, rules, key rotation, and sender CLI.
Runs an isolated server subprocess on a free port in 18991-18999 with PERCH_DATA_DIR/PERCH_SECRET_DIR
pointing to a temporary folder under workspace data/test-appsrc-*.
"""

from __future__ import annotations

import concurrent.futures
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perch import app_sources, db
from scripts import dev_seed_app_sources, mock_app_sender

NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
PAGE_HEADERS = {"Sec-Fetch-Site": "same-origin"}


def _mgmt_json(
    method: str,
    url: str,
    *,
    body: dict | list | bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict | str]:
    merged = {**PAGE_HEADERS, **(headers or {})}
    return _http_json(method, url, body=body, headers=merged, timeout=timeout)


def _pick_port(start: int = 18991, end: int = 18999) -> int:
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"127.0.0.1:{start}-{end} 无可用测试端口")


def _http_json(
    method: str,
    url: str,
    *,
    body: dict | list | bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, dict | str]:
    hdrs = dict(headers or {})
    data: bytes | None = None
    if isinstance(body, bytes):
        data = body
        hdrs.setdefault("Content-Type", "application/json")
    elif body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json; charset=utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


class IsolatedServer:
    def __init__(self, data_dir: Path, secret_dir: Path, port: int):
        self.data_dir = data_dir
        self.secret_dir = secret_dir
        self.port = port
        self.base_url = f"http://127.0.0.1:{port}"
        self.proc: subprocess.Popen | None = None
        self.verified = False

    def start(self, *, desktop_session: str | None = None) -> None:
        env = os.environ.copy()
        env.pop("PERCH_DESKTOP_HOST", None)
        env.pop("PERCH_APP_SESSION", None)
        if desktop_session is not None:
            env["PERCH_DESKTOP_HOST"] = "1"
            env["PERCH_APP_SESSION"] = desktop_session
        instance_id = secrets.token_hex(16)
        env["PERCH_INSTANCE_ID"] = instance_id
        env["PERCH_DATA_DIR"] = str(self.data_dir)
        env["PERCH_SECRET_DIR"] = str(self.secret_dir)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        self.verified = False
        self.proc = subprocess.Popen(
            [
                sys.executable,
                "-X",
                "utf8",
                str(ROOT / "perch" / "cli.py"),
                "serve",
                "--port",
                str(self.port),
                "--no-scheduler",
            ],
            cwd=str(ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        deadline = time.time() + 15.0
        while time.time() < deadline:
            if self.proc.poll() is not None:
                out, err = self.proc.communicate(timeout=3)
                raise RuntimeError(f"隔离服务提前退出 (code={self.proc.returncode}):\nOUT={out}\nERR={err}")
            try:
                st, res = _http_json("GET", f"{self.base_url}/api/health", timeout=1.0)
                if st == 200 and isinstance(res, dict) and res.get("instance_id") == instance_id:
                    self.verified = True
                    return
            except Exception:
                pass
            time.sleep(0.15)
        self.stop()
        raise RuntimeError(f"等待隔离服务 {self.base_url} 启动超时")

    def stop(self) -> None:
        if self.proc is None:
            return
        if self.proc.poll() is None:
            try:
                if self.verified:
                    _http_json("POST", f"{self.base_url}/api/shutdown", body={}, timeout=1.5)
                else:
                    self.proc.terminate()
            except Exception:
                pass
            try:
                self.proc.wait(timeout=4.0)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=3.0)
        for pipe in (self.proc.stdout, self.proc.stderr):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass
        self.proc = None


def _get_host_events(base_url: str, after: int = 0) -> tuple[list[dict], int]:
    st, res = _mgmt_json("GET", f"{base_url}/api/host/events?after={after}")
    assert st == 200 and isinstance(res, dict), (st, res)
    return list(res["events"]), int(res["latest_seq"])


def _run_sender_cli(args: list[str]) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(ROOT / "scripts" / "mock_app_sender.py")] + args,
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    data = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {"raw": proc.stdout, "stderr": proc.stderr}
    return proc.returncode, data


def _snapshot_db(db_path: Path, tables: list[str]) -> dict[str, list[tuple]]:
    conn = sqlite3.connect(str(db_path))
    try:
        snap: dict[str, list[tuple]] = {}
        for tbl in tables:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            col_sql = ", ".join(cols)
            rows = conn.execute(f"SELECT {col_sql} FROM {tbl} ORDER BY rowid ASC").fetchall()
            snap[tbl] = rows
        return snap
    finally:
        conn.close()


def test_case_9_legacy_upgrade_and_empty_state(work_dir: Path, port: int) -> None:
    """Case 9: Synthetic legacy DB upgrade preserves every existing row; empty bootstrap & RSS clean."""
    data_dir = work_dir / "case9_data"
    secret_dir = work_dir / "case9_secrets"
    data_dir.mkdir(parents=True, exist_ok=True)
    secret_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "perch.db"

    # Build a synthetic pre-app-sources DB using existing db functions
    db.init_db(db_path)
    now = db.now_ts()
    conn = db.get_conn(db_path)
    try:
        conn.execute(
            "INSERT INTO targets(target_key, target_type, bvid, title, author, jump_url, baseline_done, created_at, updated_at) "
            "VALUES ('BV1OLD000001', 'video', 'BV1OLD000001', '旧库测试视频', '旧UP', 'https://www.bilibili.com/video/BV1OLD000001', 1, ?, ?)",
            (now - 600, now - 600),
        )
        db.insert_signal_if_new(
            conn,
            {
                "target_key": "BV1OLD000001",
                "fingerprint": "fp_old_sig_1",
                "channel": "pinned_added",
                "priority": "high",
                "is_baseline": False,
                "notify_status": "sent",
                "author_name": "旧UP",
                "is_up": True,
                "title": "旧置顶",
                "content": "旧视频内容",
                "jump_url": "https://www.bilibili.com/video/BV1OLD000001#reply1",
                "source_ts": now - 500,
            },
        )
        conn.commit()
    finally:
        conn.close()
    db.upsert_pm_rule(
        {"id": "pm_old_1", "mode": "rule", "name": "旧私信规则", "keywords": "合作", "enabled": True},
        db_path=db_path,
    )
    db.upsert_notify_channel(
        "webhook_old",
        "webhook",
        "旧Webhook",
        False,
        {"url": "https://example.invalid/hook"},
        db_path=db_path,
    )
    db.update_settings({"poll_interval_min": 35, "theme": "dark"}, db_path=db_path)

    # Drop new tables to simulate pre-upgrade state strictly
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DROP TABLE IF EXISTS app_events")
        conn.execute("DROP TABLE IF EXISTS app_sources")
        conn.commit()
    finally:
        conn.close()

    watched_tables = ["targets", "signals", "pm_rules", "notify_channels", "settings", "meta"]
    before = _snapshot_db(db_path, watched_tables)

    # Boot server against the synthetic old DB (triggers init_db upgrade)
    srv = IsolatedServer(data_dir, secret_dir, port)
    try:
        srv.start()
        after = _snapshot_db(db_path, watched_tables)
        for tbl in watched_tables:
            assert before[tbl] == after[tbl], f"Table {tbl} changed after upgrade!\nBefore={before[tbl]}\nAfter={after[tbl]}"

        # Bootstrap must expose app_sources=[] and keep existing data intact
        st, boot = _http_json("GET", f"{srv.base_url}/api/bootstrap")
        assert st == 200 and isinstance(boot, dict), (st, boot)
        assert boot["app_sources"] == [], boot["app_sources"]
        assert len(boot["targets"]) == 1 and boot["targets"][0]["target_key"] == "BV1OLD000001"
        assert len(boot["pm_rules"]) == 1 and boot["pm_rules"][0]["id"] == "pm_old_1"
        assert boot["settings"]["poll_interval_min"] == 35 and boot["settings"]["theme"] == "dark"

        # Add an app source + event and verify RSS and notify_logs stay clean
        st, created = _mgmt_json("POST", f"{srv.base_url}/api/apps", body={"name": "收款助手（模拟）", "template": "payments"})
        assert st == 200 and isinstance(created, dict)
        sid, key = created["source"]["id"], created["key"]
        st, boot2 = _mgmt_json("GET", f"{srv.base_url}/api/bootstrap")
        assert st == 200 and len(boot2["app_sources"]) == 1
        assert "key" not in boot2["app_sources"][0] and "key_hash" not in boot2["app_sources"][0]
        st, ing = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{sid}/events",
            headers={"Authorization": f"Bearer {key}"},
            body={"events": [{"id": "rss_leak_check_1", "type": "sponsor", "ts": int(time.time()), "value": 99}]},
        )
        assert st == 200 and ing["accepted"] == ["rss_leak_check_1"]

        # Check RSS XML
        with NO_PROXY_OPENER.open(f"{srv.base_url}/rss.xml", timeout=5) as resp:
            rss_text = resp.read().decode("utf-8")
        assert "旧库测试视频" in rss_text
        assert "收款助手" not in rss_text and "收到方案赞助" not in rss_text and "rss_leak_check_1" not in rss_text

        # Check notify_logs untouched
        conn = sqlite3.connect(str(db_path))
        try:
            nlogs = conn.execute("SELECT COUNT(*) FROM notify_logs").fetchone()[0]
            assert nlogs == 0, f"App event leaked into notify_logs: {nlogs}"
        finally:
            conn.close()
    finally:
        srv.stop()
    print("[PASS] case_9_legacy_upgrade_and_empty_state")


def test_cases_1_to_8_and_10(work_dir: Path, port: int) -> None:
    data_dir = work_dir / "main_data"
    secret_dir = work_dir / "main_secrets"
    queue_dir = work_dir / "queues"
    queue_dir.mkdir(parents=True, exist_ok=True)

    srv = IsolatedServer(data_dir, secret_dir, port)
    try:
        srv.start()

        # Verify GET /api/apps empty
        st, listing = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        assert st == 200 and listing["sources"] == [] and len(listing["templates"]) == 2

        # Create source 1 (payments) and source 2 (tasks)
        st, pay_res = _mgmt_json("POST", f"{srv.base_url}/api/apps", body={"name": "收款助手（模拟）", "template": "payments"})
        assert st == 200 and pay_res["ok"] is True
        pay_id = pay_res["source"]["id"]
        pay_key = pay_res["key"]
        assert pay_id.startswith("app_") and pay_key.startswith("pk_")
        assert pay_res["source"]["state"] == "waiting"
        assert pay_res["source"]["backlog_notice"] is None
        assert "来源由用户在 Perch 中添加。Agent 请只向下方接收地址发送事件，不要注册来源或调用管理接口。" in pay_res["agent_text"]
        assert "不要发送任何文字" in pay_res["agent_text"]
        assert "收到 HTTP 401（密钥不对）停止发送，请用户在 Perch 里重新生成密钥后再配置。" in pay_res["agent_text"]
        assert "403" in pay_res["agent_text"]
        assert "date +%s" not in pay_res["agent_text"] and "curl -X POST" not in pay_res["agent_text"]
        assert pay_res["agent_text"].index("Python 标准库") < pay_res["agent_text"].index("PowerShell")
        assert pay_key in pay_res["agent_text"]

        # Verify raw key is NOT stored in DB (only SHA-256 hash)
        conn = sqlite3.connect(str(data_dir / "perch.db"))
        try:
            raw_hash = conn.execute("SELECT key_hash FROM app_sources WHERE id = ?", (pay_id,)).fetchone()[0]
            assert raw_hash != pay_key and len(raw_hash) == 64
        finally:
            conn.close()

        st, task_res = _mgmt_json("POST", f"{srv.base_url}/api/apps", body={"name": "渲染任务（模拟）", "template": "tasks"})
        assert st == 200 and task_res["ok"] is True
        task_id = task_res["source"]["id"]
        task_key = task_res["key"]

        # Local /test verifies popup path without flipping remote state to connected
        _, seq0 = _get_host_events(srv.base_url, 0)
        st, ltest = _mgmt_json("POST", f"{srv.base_url}/api/apps/{pay_id}/test", body={})
        assert st == 200 and ltest["source"]["state"] == "waiting"
        evs, seq0 = _get_host_events(srv.base_url, seq0)
        assert len(evs) == 1 and evs[0]["category"] == "app" and evs[0]["jump_url"] == "" and evs[0]["app_source_id"] == pay_id

        # Exercise the generated direct, no-proxy Python snippet with the isolated server.
        snippet = next(ln for ln in pay_res["agent_text"].splitlines() if ln.startswith('python -c "'))
        trial = subprocess.run([sys.executable, "-"], input=snippet[len('python -c "'):-1], text=True,
                               encoding="utf-8", capture_output=True, timeout=10)
        assert trial.returncode == 0 and len(json.loads(trial.stdout)["accepted"]) == 1
        _, seq0 = _get_host_events(srv.base_url, seq0)
        print("[PASS] agent_text_python_direct_trial")

        # Execute the actual generated PowerShell snippet from agent_text against the isolated server
        ps_lines = [ln.strip() for ln in pay_res["agent_text"].splitlines() if ln.strip().startswith("Invoke-RestMethod ")]
        assert len(ps_lines) == 1 and "-MaximumRedirection 0" in ps_lines[0]
        ps_exe = shutil.which("powershell.exe")
        if ps_exe:
            ps_cmd = ps_lines[0] + " | ConvertTo-Json -Compress"
            ps_proc = subprocess.run(
                [ps_exe, "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            assert ps_proc.returncode == 0, "PowerShell trial failed (output may contain a source key)"
            ps_json = json.loads(ps_proc.stdout.strip())
            assert ps_json.get("ok") is True and len(ps_json.get("accepted") or []) == 1, ps_json
            ps_ev_id = ps_json["accepted"][0]
            conn = sqlite3.connect(str(data_dir / "perch.db"))
            try:
                ps_row = conn.execute(
                    "SELECT type, delivery, is_read FROM app_events WHERE source_id = ? AND event_id = ?",
                    (pay_id, ps_ev_id),
                ).fetchone()
                assert ps_row == ("test", "test", 1), ps_row
            finally:
                conn.close()
            _, seq0 = _get_host_events(srv.base_url, seq0)
            print(f"[PASS] agent_text_powershell_live_test (accepted={ps_ev_id})")

        # ----- Case 1 & Case 10: Retry same event 3 times -> 1 row, 1 toast, category=app, jump_url="" -----
        now = int(time.time())
        dup_id = "RetryId_0001_xyz"
        r1 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": dup_id, "type": "sponsor", "ts": now, "value": 30}]},
        )
        r2 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": dup_id, "type": "sponsor", "ts": now, "value": 30}]},
        )
        r3 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": dup_id, "type": "sponsor", "ts": now, "value": 30}]},
        )
        assert r1[0] == 200 and r1[1]["accepted"] == [dup_id] and r1[1]["duplicate"] == []
        assert r2[0] == 200 and r2[1]["accepted"] == [] and r2[1]["duplicate"] == [dup_id]
        assert r3[0] == 200 and r3[1]["accepted"] == [] and r3[1]["duplicate"] == [dup_id]

        evs, seq1 = _get_host_events(srv.base_url, seq0)
        assert len(evs) == 1, evs
        toast = evs[0]
        assert toast["category"] == "app"
        assert toast["jump_url"] == ""
        assert toast["app_source_id"] == pay_id
        assert toast["title"] == "收款助手（模拟）"
        assert toast["badge_text"] == "收款提醒"
        assert toast["body"] == "收到方案赞助 · ¥30.00", toast

        st, apps_now = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        pay_sum = next(s for s in apps_now["sources"] if s["id"] == pay_id)
        assert pay_sum["state"] == "connected" and pay_sum["unread"] == 1
        print("[PASS] case_1_retry_dedup_and_case_10_toast_contract")

        # ----- Case 2: Same event_id across two different sources -> 1 row each -----
        shared_id = "SharedEv_9999_ab"
        s_a = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": shared_id, "type": "unmatched_payment", "ts": now, "value": 12.5}]},
        )
        s_b = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{task_id}/events",
            headers={"Authorization": f"Bearer {task_key}"},
            body={"events": [{"id": shared_id, "type": "task_done", "ts": now, "value": 252}]},
        )
        assert s_a[0] == 200 and s_a[1]["accepted"] == [shared_id]
        assert s_b[0] == 200 and s_b[1]["accepted"] == [shared_id]
        evs, seq2 = _get_host_events(srv.base_url, seq1)
        assert len(evs) == 2
        ev_pay = next(e for e in evs if e["app_source_id"] == pay_id)
        ev_task = next(e for e in evs if e["app_source_id"] == task_id)
        assert ev_pay["badge_text"] == "需要核对" and "有一笔付款没对上方案 · ¥12.50" == ev_pay["body"]
        assert ev_task["badge_text"] == "任务提醒" and "任务完成 · 用时 4 分 12 秒" == ev_task["body"]
        assert ev_pay["jump_url"] == "" and ev_task["jump_url"] == ""
        print("[PASS] case_2_cross_source_same_id")

        # ----- Case 7: Invalid payloads & plain-Chinese last_error.text -----
        bad_cases = [
            ({"id": "bad_fld_01", "type": "sponsor", "ts": now, "title": "偷传文字"}, "unknown_field", "带了不允许的内容"),
            ({"id": "bad_fld_02", "type": "sponsor", "ts": now, "url": "https://evil.invalid"}, "unknown_field", "带了不允许的内容"),
            ({"id": "bad_fld_03", "type": "sponsor", "ts": now, "cmd": "calc.exe"}, "unknown_field", "带了不允许的内容"),
            ({"id": "x" * 65, "type": "sponsor", "ts": now}, "bad_id", "编号格式不对"),
            ({"id": "short", "type": "sponsor", "ts": now}, "bad_id", "编号格式不对"),
            ({"id": "bad_id space!", "type": "sponsor", "ts": now}, "bad_id", "编号格式不对"),
            ({"id": "bad_type_01", "type": "task_done", "ts": now}, "unknown_type", "事件类型不在允许范围"),
            ({"id": "bad_ts_old1", "type": "sponsor", "ts": now - 31 * 86400}, "bad_ts", "时间不对"),
            ({"id": "bad_ts_fut1", "type": "sponsor", "ts": now + 600}, "bad_ts", "时间不对"),
            ({"id": "bad_ts_flt1", "type": "sponsor", "ts": float(now)}, "bad_ts", "时间不对"),
            ({"id": "bad_val_hi1", "type": "sponsor", "ts": now, "value": 2e9}, "bad_value", "数值不对"),
            ({"id": "bad_val_bl1", "type": "sponsor", "ts": now, "value": True}, "bad_value", "数值不对"),
            ({"id": "bad_val_sn1", "type": "sponsor", "ts": now, "sender_notified": "yes"}, "bad_value", "数值不对"),
        ]
        conn = sqlite3.connect(str(data_dir / "perch.db"))
        count_before_bad = conn.execute("SELECT COUNT(*) FROM app_events WHERE source_id = ?", (pay_id,)).fetchone()[0]
        conn.close()

        for payload_ev, expected_reason, expected_zh in bad_cases:
            st, res = _http_json(
                "POST",
                f"{srv.base_url}/api/apps/{pay_id}/events",
                headers={"Authorization": f"Bearer {pay_key}"},
                body={"events": [payload_ev]},
            )
            assert st == 200 and res["accepted"] == [] and len(res["rejected"]) == 1, (payload_ev, st, res)
            assert res["rejected"][0]["reason"] == expected_reason, (payload_ev, res)
            _, cur_apps = _mgmt_json("GET", f"{srv.base_url}/api/apps")
            ps = next(s for s in cur_apps["sources"] if s["id"] == pay_id)
            assert ps["state"] == "connected" and ps["last_error"]["text"] == expected_zh, (expected_zh, ps)

        # NaN raw JSON must be rejected with bad_value
        st, nan_res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body=b'{"events":[{"id":"bad_val_nan1","type":"sponsor","ts":' + str(now).encode() + b',"value":NaN}]}',
        )
        assert st == 200 and nan_res["rejected"][0]["reason"] == "bad_value", nan_res

        # Oversized batch (>50 events) -> 400
        too_many = [{"id": f"batch_item_{i:04d}", "type": "sponsor", "ts": now} for i in range(51)]
        st, res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": too_many},
        )
        assert st == 400 and res["error"] == "bad_request", (st, res)

        # Oversized body (>32 KB) -> 400 (note: OS socket buffers >=64KB handle this cleanly)
        huge_body = b'{"events":[],"pad":"' + (b"a" * 34000) + b'"}'
        st, res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body=huge_body,
        )
        assert st == 400 and res["error"] == "bad_request", (st, res)

        # Bad key -> 401 bad_key & plain-Chinese "密钥不对"
        st, res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": "Bearer pk_wrong_key"},
            body={"events": [{"id": "bad_key_ev_01", "type": "sponsor", "ts": now}]},
        )
        assert st == 401 and res["error"] == "bad_key", (st, res)
        _, cur_apps = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        ps = next(s for s in cur_apps["sources"] if s["id"] == pay_id)
        assert ps["state"] == "connected" and ps["last_error"]["text"] == "密钥不对"

        # DB row count must be unchanged after ALL invalid attempts
        conn = sqlite3.connect(str(data_dir / "perch.db"))
        count_after_bad = conn.execute("SELECT COUNT(*) FROM app_events WHERE source_id = ?", (pay_id,)).fetchone()[0]
        conn.close()
        assert count_after_bad == count_before_bad, (count_before_bad, count_after_bad)
        print("[PASS] case_7_invalid_payloads_and_plain_errors")

        # ----- Case 8: Cross-origin & non-page requests blocked by same-origin + Sec-Fetch-Site guard -----
        for cross_hdrs, desc in [
            ({"Origin": "https://evil.example"}, "cross-origin Origin"),
            ({"Sec-Fetch-Site": "cross-site"}, "Sec-Fetch-Site cross-site"),
            ({"Sec-Fetch-Site": "same-site"}, "Sec-Fetch-Site same-site"),
            ({"Host": f"evil.example:{port}"}, "spoofed Host"),
        ]:
            conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                req_hdrs = {"Host": f"127.0.0.1:{port}", **cross_hdrs}
                conn_http.request("GET", "/api/apps", headers=req_hdrs)
                resp = conn_http.getresponse()
                resp.read()
                assert resp.status == 403, f"{desc} GET /api/apps got {resp.status}"
            finally:
                conn_http.close()

            conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                payload = json.dumps({"events": []})
                req_hdrs = {
                    "Host": f"127.0.0.1:{port}",
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {pay_key}",
                    **cross_hdrs,
                }
                conn_http.request("POST", f"/api/apps/{pay_id}/events", body=payload, headers=req_hdrs)
                resp = conn_http.getresponse()
                resp.read()
                assert resp.status == 403, f"{desc} POST /api/apps/<id>/events got {resp.status}"
            finally:
                conn_http.close()

        # Management endpoints WITHOUT Sec-Fetch-Site: same-origin MUST return 403 page_only with zero DB mutation
        db_file = data_dir / "perch.db"
        snap_before_page_guard = _snapshot_db(db_file, ["app_sources", "app_events"])
        for m_method, m_path, m_body in [
            ("GET", "/api/apps", None),
            ("GET", f"/api/apps/{pay_id}/records", None),
            ("POST", "/api/apps", {"name": "偷注册来源", "template": "tasks"}),
            ("POST", f"/api/apps/{pay_id}/rotate-key", {}),
            ("POST", f"/api/apps/{pay_id}/revoke", {}),
            ("PATCH", f"/api/apps/{pay_id}", {"status": "paused"}),
            ("POST", f"/api/apps/{pay_id}/test", {}),
            ("POST", f"/api/apps/{pay_id}/read-all", {}),
            ("DELETE", f"/api/apps/{pay_id}", None),
        ]:
            for bad_hdrs in ({}, {"Sec-Fetch-Site": "none"}):
                st, res = _http_json(m_method, f"{srv.base_url}{m_path}", body=m_body, headers=bad_hdrs)
                assert st == 403 and isinstance(res, dict) and res.get("error") == "page_only", (m_method, m_path, bad_hdrs, st, res)
                assert res.get("message") == "请在 Perch 窗口里操作", (m_method, m_path, res)

        # Event endpoint WITH Sec-Fetch-Site: same-origin MUST be rejected (browser page shouldn't emit events)
        st, ev_page_rej = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}", "Sec-Fetch-Site": "same-origin"},
            body={"events": [{"id": "page_ev_blocked_1", "type": "sponsor", "ts": now, "value": 10}]},
        )
        assert st == 403 and isinstance(ev_page_rej, dict) and ev_page_rej.get("error") == "page_only", (st, ev_page_rej)

        snap_after_page_guard = _snapshot_db(db_file, ["app_sources", "app_events"])
        assert snap_before_page_guard == snap_after_page_guard, "DB changed after blocked non-page/page_only requests!"

        # Event endpoint WITH Sec-Fetch-Site: none (direct user/tool navigation) is still allowed with valid key
        st, ev_none_ok = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}", "Sec-Fetch-Site": "none"},
            body={"events": [{"id": "none_hdr_ev_0001", "type": "sponsor", "ts": now, "value": 1}]},
        )
        assert st == 200 and ev_none_ok["accepted"] == ["none_hdr_ev_0001"], (st, ev_none_ok)
        _, seq2 = _get_host_events(srv.base_url, 0)
        print("[PASS] case_8_cross_origin_and_page_only_blocked")

        # ----- Case 5: DND muted record, test bypass, paused, ignored, min_value -----
        st, _ = _http_json("POST", f"{srv.base_url}/api/settings", body={"desktop_dnd": True})
        assert st == 200
        _, seq5_start = _get_host_events(srv.base_url, seq2)

        st, muted_res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "dnd_muted_ev_01", "type": "sponsor", "ts": now, "value": 50}]},
        )
        assert st == 200 and muted_res["accepted"] == ["dnd_muted_ev_01"]
        evs, seq5_mid = _get_host_events(srv.base_url, seq5_start)
        assert evs == [], f"DND failed, toast emitted: {evs}"

        # test event MUST bypass DND and not count as unread
        st, t_res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "dnd_test_ev_001", "type": "test", "ts": now}]},
        )
        assert st == 200 and t_res["accepted"] == ["dnd_test_ev_001"]
        evs, seq5_end = _get_host_events(srv.base_url, seq5_mid)
        assert len(evs) == 1 and evs[0]["body"] == "试发成功" and evs[0]["category"] == "app"

        # Verify DND record label
        st, recs = _mgmt_json("GET", f"{srv.base_url}/api/apps/{pay_id}/records?limit=50")
        assert st == 200
        rec_muted = next(r for r in recs["records"] if r["event_id"] == "dnd_muted_ev_01")
        assert rec_muted["delivery"] == "muted" and rec_muted["delivery_text"] == "免打扰期间收到"

        # Disable DND, test min_value + ignored + paused
        _http_json("POST", f"{srv.base_url}/api/settings", body={"desktop_dnd": False})
        st, _ = _mgmt_json(
            "PATCH",
            f"{srv.base_url}/api/apps/{pay_id}",
            body={"rules": {"sponsor": {"action": "toast", "min_value": 20}, "unmatched_payment": {"action": "ignore"}}},
        )
        assert st == 200
        st, _ = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={
                "events": [
                    {"id": "low_val_ev_0001", "type": "sponsor", "ts": now, "value": 10},
                    {"id": "ignored_ev_0001", "type": "unmatched_payment", "ts": now, "value": 99},
                    {"id": "high_val_ev_001", "type": "sponsor", "ts": now, "value": 25},
                ]
            },
        )
        assert st == 200
        evs, seq5_rules = _get_host_events(srv.base_url, seq5_end)
        assert len(evs) == 1 and "¥25.00" in evs[0]["body"], evs
        _, recs = _mgmt_json("GET", f"{srv.base_url}/api/apps/{pay_id}/records?limit=50")
        assert not any(r["event_id"] == "ignored_ev_0001" for r in recs["records"])
        low_rec = next(r for r in recs["records"] if r["event_id"] == "low_val_ev_0001")
        assert low_rec["delivery"] == "record" and low_rec["delivery_text"] == "只记录"
        # Retry ignored event -> must still dedup as duplicate!
        st, ig_dup = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "ignored_ev_0001", "type": "unmatched_payment", "ts": now, "value": 99}]},
        )
        assert st == 200 and ig_dup["duplicate"] == ["ignored_ev_0001"]

        # Paused source -> record only with delivery='paused', state='paused'
        st, p_res = _mgmt_json("PATCH", f"{srv.base_url}/api/apps/{pay_id}", body={"status": "paused"})
        assert st == 200 and p_res["source"]["state"] == "paused"
        _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "paused_ev_00001", "type": "sponsor", "ts": now, "value": 100}]},
        )
        evs, seq5_paused = _get_host_events(srv.base_url, seq5_rules)
        assert evs == []
        _, recs = _mgmt_json("GET", f"{srv.base_url}/api/apps/{pay_id}/records?limit=50")
        p_rec = next(r for r in recs["records"] if r["event_id"] == "paused_ev_00001")
        assert p_rec["delivery"] == "paused" and p_rec["delivery_text"] == "暂停期间收到"
        # Resume & reset rules for case 3
        _mgmt_json(
            "PATCH",
            f"{srv.base_url}/api/apps/{pay_id}",
            body={"status": "active", "rules": {"sponsor": {"action": "toast", "min_value": 0}, "unmatched_payment": {"action": "toast", "min_value": 0}}},
        )
        print("[PASS] case_5_dnd_muted_paused_ignored_min_value")

        # ----- Case 4: Offline queue, exponential backoff, fallback sender_notified, recovery -----
        dead_port = _pick_port(18991, 18999)
        if dead_port == port:
            dead_port = port + 1
        q4 = queue_dir / "q4_backoff.json"
        rc, out = _run_sender_cli(
            ["--queue", str(q4), "--template", "tasks", "--emit", "task_done", "--value", "120"]
        )
        assert rc == 0 and out["pending_count"] == 1
        # Attempt 1 against unreachable port -> backoff 2s
        rc, f1 = _run_sender_cli(
            [
                "--queue", str(q4),
                "--url", f"http://127.0.0.1:{dead_port}/api/apps/{task_id}/events",
                "--key", task_key,
                "--backoff-base", "2",
                "--timeout", "1",
                "--flush",
            ]
        )
        assert rc == 1 and f1["ok"] is False and f1["pending_count"] == 1
        s1 = mock_app_sender.load_queue(q4)
        assert s1["pending"][0]["attempts"] == 1 and s1["pending"][0]["backoff_sec"] == 2.0
        # Attempt 2 with --force-due -> exponential backoff doubles to 4s
        rc, f2 = _run_sender_cli(
            [
                "--queue", str(q4),
                "--url", f"http://127.0.0.1:{dead_port}/api/apps/{task_id}/events",
                "--key", task_key,
                "--backoff-base", "2",
                "--timeout", "1",
                "--force-due",
                "--offline-fallback-min", "0",
                "--flush",
            ]
        )
        assert rc == 1 and f2["pending_count"] == 1 and len(f2["fallback_triggered"]) == 1
        s2 = mock_app_sender.load_queue(q4)
        assert s2["pending"][0]["attempts"] == 2 and s2["pending"][0]["backoff_sec"] == 4.0
        assert s2["pending"][0]["event"]["sender_notified"] is True

        # Recover to live port & flush -> delivered once, recorded as sender (no toast!)
        _, seq4 = _get_host_events(srv.base_url, seq5_paused)
        rc, f3 = _run_sender_cli(
            [
                "--queue", str(q4),
                "--url", f"{srv.base_url}/api/apps/{task_id}/events",
                "--key", task_key,
                "--force-due",
                "--flush",
            ]
        )
        assert rc == 0 and f3["ok"] is True and len(f3["accepted"]) == 1 and f3["pending_count"] == 0
        evs, seq4_after = _get_host_events(srv.base_url, seq4)
        assert evs == [], f"sender_notified event must not pop toast: {evs}"
        _, trecs = _mgmt_json("GET", f"{srv.base_url}/api/apps/{task_id}/records?limit=20")
        sn_rec = next(r for r in trecs["records"] if r["event_id"] == f3["accepted"][0])
        assert sn_rec["delivery"] == "sender" and sn_rec["delivery_text"] == "应用已自己提醒"
        print("[PASS] case_4_network_recovery_backoff_and_sender_notified")

        # ----- Case 3: Perch stopped while sender queues 5 backlog events, restart -> 5 received, backlog, 1 merged card -----
        q3 = queue_dir / "q3_restart.json"
        srv.stop()
        past_ts = int(time.time()) - 900  # 15 minutes ago (> 300s threshold)
        _run_sender_cli(["--queue", str(q3), "--template", "payments", "--emit", "sponsor", "--value", "15", "--count", "4", "--ts", str(past_ts)])
        _run_sender_cli(["--queue", str(q3), "--template", "payments", "--emit", "unmatched_payment", "--value", "28", "--ts", str(past_ts)])
        assert mock_app_sender.load_queue(q3)["pending"].__len__() == 5

        # Restart Perch on same data dir & port
        srv.start()
        _, seq3_start = _get_host_events(srv.base_url, 0)
        rc, f_back = _run_sender_cli(
            [
                "--queue", str(q3),
                "--url", f"{srv.base_url}/api/apps/{pay_id}/events",
                "--key", pay_key,
                "--flush",
            ]
        )
        assert rc == 0 and len(f_back["accepted"]) == 5 and f_back["pending_count"] == 0, f_back
        evs, seq3_end = _get_host_events(srv.base_url, seq3_start)
        assert len(evs) == 1, f"Expected 1 merged card for 5 backlog events, got {len(evs)}: {evs}"
        merged = evs[0]
        assert merged["category"] == "app" and merged["jump_url"] == ""
        assert "补收 5 条离线期间的记录" in merged["body"] and "1 条需要核对" in merged["body"], merged

        st, apps_bl = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        p_bl = next(s for s in apps_bl["sources"] if s["id"] == pay_id)
        assert p_bl["backlog_notice"] is not None and p_bl["backlog_notice"]["count"] == 5, p_bl["backlog_notice"]

        # Verify all 5 are marked is_backlog=True
        _, brecs = _mgmt_json("GET", f"{srv.base_url}/api/apps/{pay_id}/records?limit=50")
        accepted_set = set(f_back["accepted"])
        bl_rows = [r for r in brecs["records"] if r["event_id"] in accepted_set]
        assert len(bl_rows) == 5 and all(r["is_backlog"] for r in bl_rows)

        # Acknowledge backlog banner via PATCH {backlog_ack: true}
        st, ack_res = _mgmt_json("PATCH", f"{srv.base_url}/api/apps/{pay_id}", body={"backlog_ack": True})
        assert st == 200 and ack_res["source"]["backlog_notice"] is None, ack_res

        # Mark all read
        st, ra_res = _mgmt_json("POST", f"{srv.base_url}/api/apps/{pay_id}/read-all", body={})
        assert st == 200 and ra_res["source"]["unread"] == 0
        print("[PASS] case_3_restart_backlog_merged_card_and_ack")

        # ----- Key rotation -----
        st, rot = _mgmt_json("POST", f"{srv.base_url}/api/apps/{pay_id}/rotate-key", body={})
        assert st == 200 and rot["key"].startswith("pk_") and rot["key"] != pay_key
        new_key = rot["key"]
        st, old_fail = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "old_key_ev_0001", "type": "sponsor", "ts": int(time.time())}]},
        )
        assert st == 401 and old_fail["error"] == "bad_key"
        st, new_ok = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {new_key}"},
            body={"events": [{"id": "new_key_ev_0001", "type": "sponsor", "ts": int(time.time()), "value": 5}]},
        )
        assert st == 200 and new_ok["accepted"] == ["new_key_ev_0001"]
        pay_key = new_key

        # ----- Case 6: Revoke -> 403 source_revoked, no DB insert, sender stops on 403, DELETE allowed only after revoke -----
        st, del_denied = _mgmt_json("DELETE", f"{srv.base_url}/api/apps/{pay_id}")
        assert st == 400 and del_denied["error"] == "not_revoked"

        conn = sqlite3.connect(str(data_dir / "perch.db"))
        cnt_before_rev = conn.execute("SELECT COUNT(*) FROM app_events WHERE source_id = ?", (pay_id,)).fetchone()[0]
        conn.close()

        st, rev = _mgmt_json("POST", f"{srv.base_url}/api/apps/{pay_id}/revoke", body={})
        assert st == 200 and rev["source"]["status"] == "revoked" and rev["source"]["state"] == "revoked"

        for method, suffix, body in (("POST", "/read-all", {}), ("PATCH", "", {"backlog_ack": True})):
            st, result = _mgmt_json(method, f"{srv.base_url}/api/apps/{pay_id}{suffix}", body=body)
            assert st == 400 and result["error"] == "source_revoked"
        st, second = _mgmt_json("POST", f"{srv.base_url}/api/apps/{pay_id}/revoke")
        assert st == 200 and second == rev
        q6 = queue_dir / "q6_revoked.json"
        _run_sender_cli(["--queue", str(q6), "--template", "payments", "--emit", "sponsor", "--value", "88"])
        rc, f_rev = _run_sender_cli(
            [
                "--queue", str(q6),
                "--url", f"{srv.base_url}/api/apps/{pay_id}/events",
                "--key", pay_key,
                "--flush",
            ]
        )
        assert rc == 1 and f_rev["status"] == 403 and f_rev["stopped"] is True and f_rev["stop_reason"] == "source_revoked", f_rev
        # Second flush must not send HTTP requests (stays stopped)
        rc, f_rev2 = _run_sender_cli(
            [
                "--queue", str(q6),
                "--url", f"{srv.base_url}/api/apps/{pay_id}/events",
                "--key", pay_key,
                "--flush",
            ]
        )
        assert rc == 1 and f_rev2["stopped"] is True and f_rev2["sent_batches"] == 0, f_rev2

        conn = sqlite3.connect(str(data_dir / "perch.db"))
        cnt_after_rev = conn.execute("SELECT COUNT(*) FROM app_events WHERE source_id = ?", (pay_id,)).fetchone()[0]
        conn.close()
        assert cnt_after_rev == cnt_before_rev

        # DELETE succeeds after revoke and cleans up events
        st, del_ok = _mgmt_json("DELETE", f"{srv.base_url}/api/apps/{pay_id}")
        assert st == 200 and del_ok["ok"] is True
        st, del_404 = _mgmt_json("GET", f"{srv.base_url}/api/apps/{pay_id}/records")
        assert st == 404
        print("[PASS] case_6_revoke_403_stop_and_delete")
    finally:
        srv.stop()


def test_dev_seed_states(work_dir: Path) -> None:
    for st_name in ("empty", "active", "backlog", "error", "revoked"):
        d = work_dir / f"seed_{st_name}"
        res = dev_seed_app_sources.seed_state(d, st_name)
        assert res["ok"] is True and res["state"] == st_name
        if st_name == "empty":
            assert res["sources"] == []
        elif st_name == "active":
            assert len(res["sources"]) == 2
            assert all(s["state"] == "connected" for s in res["sources"])
        elif st_name == "backlog":
            pay = next(s for s in res["sources"] if s["template"] == "payments")
            assert pay["backlog_notice"] and pay["backlog_notice"]["count"] == 12
        elif st_name == "error":
            pay = next(s for s in res["sources"] if s["template"] == "payments")
            assert pay["state"] == "error" and pay["last_error"]["text"] == "带了不允许的内容"
        elif st_name == "revoked":
            pay = next(s for s in res["sources"] if s["template"] == "payments")
            assert pay["state"] == "revoked" and pay["status"] == "revoked" and pay["unread"] == 0

    # Portable mode guard (portable.flag) must block both root and data/ subfolder
    portable_root = work_dir / "fake_portable_perch"
    portable_data = portable_root / "data"
    portable_sub = portable_data / "nested"
    portable_sub.mkdir(parents=True, exist_ok=True)
    (portable_root / "portable.flag").write_text("1", encoding="utf-8")
    for blocked in (portable_root, portable_data, portable_sub):
        try:
            dev_seed_app_sources._guard_isolated_dir(blocked)
            raise AssertionError(f"Expected SystemExit for portable dir: {blocked}")
        except SystemExit as exc:
            assert "portable.flag" in str(exc), str(exc)
    print("[PASS] dev_seed_all_5_states_and_portable_guard")


def _send_raw_http(port: int, raw_req: bytes) -> tuple[int, dict[str, str], bytes]:
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as sock:
        sock.sendall(raw_req)
        chunks: list[bytes] = []
        while True:
            try:
                part = sock.recv(65536)
            except socket.timeout:
                break
            if not part:
                break
            chunks.append(part)
            joined = b"".join(chunks)
            if b"\r\n\r\n" in joined:
                hdr_raw, body_raw = joined.split(b"\r\n\r\n", 1)
                clen = None
                for ln in hdr_raw.decode("iso-8859-1", errors="replace").split("\r\n")[1:]:
                    if ":" in ln:
                        k, v = ln.split(":", 1)
                        if k.strip().lower() == "content-length":
                            clen = int(v.strip())
                if clen is not None and len(body_raw) >= clen:
                    break
        data = b"".join(chunks)
    head_bytes, _, body_bytes = data.partition(b"\r\n\r\n")
    lines = head_bytes.decode("iso-8859-1", errors="replace").split("\r\n")
    status = int(lines[0].split(" ", 2)[1])
    hdrs: dict[str, str] = {}
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, hdrs, body_bytes


def test_hardening_edge_cases_and_concurrency(work_dir: Path, port: int) -> None:
    """Covers P0/P1/P2 audit fixes: Keep-Alive, Transfer-Encoding/CL, Host validation, BigInt/numeric bounds,
    cross-second backlog_notice, health/host unread totals, duplicate non-wash, mixed/test toasts,
    concurrent dedup, rotate-key auth re-check, and mock_app_sender 401/multi-batch/per-entry fallback."""
    # Unit test: _base_url_from_handler strict Host validation
    class _FakeServer:
        server_port = 18995

    class _FakeHandler:
        def __init__(self, host_val: str | None):
            self.headers = {"Host": host_val} if host_val is not None else {}
            self.server = _FakeServer()

    assert app_sources._base_url_from_handler(_FakeHandler("127.0.0.1:18995")) == "http://127.0.0.1:18995"
    assert app_sources._base_url_from_handler(_FakeHandler("localhost:18995")) == "http://localhost:18995"
    assert app_sources._base_url_from_handler(_FakeHandler("[::1]:18995")) == "http://[::1]:18995"
    for bad_host in (
        '127.0.0.1:18995" -X EVIL',
        "127.0.0.1:18995\r\nX-Injected: 1",
        "127.0.0.1:18995\n",
        "evil host:18995",
        "example.org:18995",
        "[2001:db8::1]:18995",
        "127.0.0.1:99999",
        "127.0.0.1:0",
        "[:::1]:18995",
        "[::zzz]:18995",
        "user@127.0.0.1:18995",
        "",
    ):
        assert app_sources._base_url_from_handler(_FakeHandler(bad_host)) == "http://127.0.0.1:18995", bad_host
    from unittest.mock import patch
    with patch.object(urllib.request, "build_opener", side_effect=AssertionError("unexpected request")):
        for url in ("http://example.org/api/apps/test/events", "http://user@localhost:80/api/apps/test/events",
                    "http://127.0.0.1:80/api/apps", "http://localhost:65536/api/apps/test/events"):
            assert mock_app_sender._post_events(url, "dummy", [], 1)[0] == 400
    assert mock_app_sender._NoRedirect().redirect_request(None, None, 302, "", {}, "http://example.org") is None
    print("[PASS] local_sender_and_host_header_sanitization")

    data_dir = work_dir / "hardening_data"
    secret_dir = work_dir / "hardening_secrets"
    queue_dir = work_dir / "hardening_queues"
    queue_dir.mkdir(parents=True, exist_ok=True)

    srv = IsolatedServer(data_dir, secret_dir, port)
    try:
        srv.start()

        # Create active payment source, revoked payment source, and task source
        st, pay_res = _mgmt_json("POST", f"{srv.base_url}/api/apps", body={"name": "审计收款", "template": "payments"})
        assert st == 200
        pay_id, pay_key = pay_res["source"]["id"], pay_res["key"]
        assert "请仅在本机保存密钥" in pay_res["agent_text"]
        assert "SECURITY.md" in pay_res["agent_text"]
        assert "代理" in pay_res["agent_text"]

        st, rev_res = _mgmt_json("POST", f"{srv.base_url}/api/apps", body={"name": "将撤销来源", "template": "payments"})
        assert st == 200
        rev_id, rev_key = rev_res["source"]["id"], rev_res["key"]

        st, task_res = _mgmt_json("POST", f"{srv.base_url}/api/apps", body={"name": "审计任务", "template": "tasks"})
        assert st == 200
        task_id, task_key = task_res["source"]["id"], task_res["key"]

        # 1. Mixed-case Sec-Fetch-Site & absolute-URI check in parse_request
        abs_req = (
            f"GET http://127.0.0.1:{port}/api/apps HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            f"Sec-Fetch-Site: Cross-Site\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        raw_st, raw_hdrs, _ = _send_raw_http(port, abs_req)
        assert raw_st == 403, (raw_st, raw_hdrs)

        # 2. HTTP/1.1 Keep-Alive: 401/403/404 with unread body MUST send Connection: close and NEVER desync next request
        now = int(time.time())
        body_payload = json.dumps({"events": [{"id": "keepalive_ev_01", "type": "sponsor", "ts": now, "value": 10}]}).encode("utf-8")

        # Put rev_id into revoked state after adding 2 unread events (also used later for unread check)
        st, _ = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{rev_id}/events",
            headers={"Authorization": f"Bearer {rev_key}"},
            body={"events": [
                {"id": "rev_unread_ev_01", "type": "sponsor", "ts": now, "value": 11},
                {"id": "rev_unread_ev_02", "type": "sponsor", "ts": now, "value": 22},
            ]},
        )
        assert st == 200
        st, _ = _mgmt_json("POST", f"{srv.base_url}/api/apps/{rev_id}/revoke", body={})
        assert st == 200

        conn_ka = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            for req_path, req_hdrs, expected_status in [
                (
                    f"/api/apps/{pay_id}/events",
                    {"Authorization": "Bearer pk_wrong_ka", "Content-Type": "application/json"},
                    401,
                ),
                (
                    f"/api/apps/{rev_id}/events",
                    {"Authorization": f"Bearer {rev_key}", "Content-Type": "application/json"},
                    403,
                ),
                (
                    "/api/apps/app_nonexistent00/events",
                    {"Authorization": f"Bearer {pay_key}", "Content-Type": "application/json"},
                    404,
                ),
                (
                    "/api/apps",
                    {"Content-Type": "application/json"},  # missing Sec-Fetch-Site -> 403 page_only
                    403,
                ),
            ]:
                conn_ka.request("POST", req_path, body=body_payload, headers=req_hdrs)
                resp = conn_ka.getresponse()
                resp.read()
                assert resp.status == expected_status, (req_path, resp.status)
                assert (resp.getheader("Connection") or "").lower() == "close", (req_path, resp.getheaders())

                # Immediately follow with a normal request on the same HTTPConnection object (must not desync!)
                conn_ka.request("GET", "/api/health")
                ok_resp = conn_ka.getresponse()
                ok_data = json.loads(ok_resp.read().decode("utf-8"))
                assert ok_resp.status == 200 and ok_data.get("ok") is True, (req_path, ok_resp.status, ok_data)
        finally:
            conn_ka.close()

        # 3. Transfer-Encoding: chunked and malformed/duplicate/negative Content-Length rejected with Connection: close
        for desc, raw_req in [
            (
                "chunked TE",
                (
                    f"POST /api/apps/{pay_id}/events HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    f"Authorization: Bearer {pay_key}\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Transfer-Encoding: chunked\r\n\r\n"
                    f"2\r\n{{}}\r\n0\r\n\r\n"
                ).encode("ascii"),
            ),
            (
                "duplicate Content-Length",
                (
                    f"POST /api/apps/{pay_id}/events HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    f"Authorization: Bearer {pay_key}\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: 2\r\n"
                    f"Content-Length: 2\r\n\r\n{{}}"
                ).encode("ascii"),
            ),
            (
                "negative Content-Length",
                (
                    f"POST /api/apps/{pay_id}/events HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    f"Authorization: Bearer {pay_key}\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: -5\r\n\r\n"
                ).encode("ascii"),
            ),
            (
                "non-digit Content-Length",
                (
                    f"POST /api/apps/{pay_id}/events HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    f"Authorization: Bearer {pay_key}\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: +10\r\n\r\n"
                ).encode("ascii"),
            ),
        ]:
            st_raw, hdrs_raw, body_raw = _send_raw_http(port, raw_req)
            parsed_raw = json.loads(body_raw.decode("utf-8"))
            assert st_raw == 400 and parsed_raw.get("error") == "bad_request", (desc, st_raw, parsed_raw)
            assert hdrs_raw.get("connection", "").lower() == "close", (desc, hdrs_raw)
        print("[PASS] keep_alive_and_transfer_header_hardening")

        # 4. BigInt (400 digits) OverflowError protection + ts bool + -0.0 + negative + 9.999 rounding vs min_value=10 + task_failed/test value=None
        big_int_str = "9" * 400
        raw_big_event = (
            f'{{"events":[{{"id":"bigint_ev_0001","type":"sponsor","ts":{now},"value":{big_int_str}}}]}}'
        ).encode("utf-8")
        st, big_res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body=raw_big_event,
        )
        assert st == 200 and big_res["rejected"] == [{"id": "bigint_ev_0001", "reason": "bad_value"}], (st, big_res)

        raw_big_min = f'{{"rules":{{"sponsor":{{"min_value":{big_int_str}}}}}}}'.encode("utf-8")
        st, big_min_res = _mgmt_json("PATCH", f"{srv.base_url}/api/apps/{pay_id}", body=raw_big_min)
        assert st == 400 and big_min_res["error"] == "bad_request", (st, big_min_res)

        # ts: true / false, negative amounts, negative task_done duration
        st, bad_num_res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={
                "events": [
                    {"id": "ts_bool_true_1", "type": "sponsor", "ts": True, "value": 10},
                    {"id": "ts_bool_false1", "type": "sponsor", "ts": False, "value": 10},
                    {"id": "neg_sponsor_01", "type": "sponsor", "ts": now, "value": -1},
                    {"id": "neg_unmatch_01", "type": "unmatched_payment", "ts": now, "value": -0.01},
                ]
            },
        )
        assert st == 200 and bad_num_res["accepted"] == [], bad_num_res
        reasons = {r["id"]: r["reason"] for r in bad_num_res["rejected"]}
        assert reasons == {
            "ts_bool_true_1": "bad_ts",
            "ts_bool_false1": "bad_ts",
            "neg_sponsor_01": "bad_value",
            "neg_unmatch_01": "bad_value",
        }, reasons

        st, neg_task_res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{task_id}/events",
            headers={"Authorization": f"Bearer {task_key}"},
            body={
                "events": [
                    {"id": "neg_task_done1", "type": "task_done", "ts": now, "value": -5},
                    {"id": "task_fail_val1", "type": "task_failed", "ts": now, "value": 88},
                    {"id": "test_with_val1", "type": "test", "ts": now, "value": 99},
                ]
            },
        )
        assert st == 200 and set(neg_task_res["accepted"]) == {"task_fail_val1", "test_with_val1"}, neg_task_res
        assert neg_task_res["rejected"] == [{"id": "neg_task_done1", "reason": "bad_value"}], neg_task_res
        _, task_recs = _mgmt_json("GET", f"{srv.base_url}/api/apps/{task_id}/records?limit=20")
        for eid in ("task_fail_val1", "test_with_val1"):
            rec = next(r for r in task_recs["records"] if r["event_id"] == eid)
            assert rec["value"] is None and rec["value_text"] == "", rec

        # -0.0 normalized to +0.0, and 9.999 rounding consistency with min_value=10
        st, _ = _mgmt_json(
            "PATCH",
            f"{srv.base_url}/api/apps/{pay_id}",
            body={"rules": {"sponsor": {"action": "toast", "min_value": 10}}},
        )
        assert st == 200
        raw_round_body = (
            f'{{"events":['
            f'{{"id":"neg_zero_ev_01","type":"sponsor","ts":{now},"value":-0.0}},'
            f'{{"id":"round_up_ev_01","type":"sponsor","ts":{now},"value":9.999}},'
            f'{{"id":"round_dn_ev_01","type":"sponsor","ts":{now},"value":9.994}}'
            f']}}'
        ).encode("utf-8")
        st, round_res = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body=raw_round_body,
        )
        assert st == 200 and len(round_res["accepted"]) == 3, round_res
        _, pay_recs = _mgmt_json("GET", f"{srv.base_url}/api/apps/{pay_id}/records?limit=20")
        r_zero = next(r for r in pay_recs["records"] if r["event_id"] == "neg_zero_ev_01")
        r_up = next(r for r in pay_recs["records"] if r["event_id"] == "round_up_ev_01")
        r_dn = next(r for r in pay_recs["records"] if r["event_id"] == "round_dn_ev_01")
        assert r_zero["value"] == 0.0 and math.copysign(1.0, r_zero["value"]) > 0, r_zero
        assert r_up["value"] == 10.0 and r_up["value_text"] == "¥10.00" and r_up["delivery"] == "toast", r_up
        assert r_dn["value"] == 9.99 and r_dn["value_text"] == "¥9.99" and r_dn["delivery"] == "record", r_dn
        # Reset min_value back to 0
        _mgmt_json("PATCH", f"{srv.base_url}/api/apps/{pay_id}", body={"rules": {"sponsor": {"action": "toast", "min_value": 0}}})
        print("[PASS] bigint_numeric_bounds_and_rounding")

        # 5. duplicate resend MUST NOT wash away last_error or bump last_event_at
        st, ok1 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "dup_nowash_ev1", "type": "sponsor", "ts": now, "value": 15}]},
        )
        assert st == 200 and ok1["accepted"] == ["dup_nowash_ev1"]
        _, apps_s1 = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        t_before_err = next(s for s in apps_s1["sources"] if s["id"] == pay_id)["last_event_at"]

        st, bad1 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "dup_err_ev_001", "type": "sponsor", "ts": now, "extra": "nope"}]},
        )
        assert st == 200 and bad1["rejected"][0]["reason"] == "unknown_field"
        time.sleep(1.1)

        st, dup1 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "dup_nowash_ev1", "type": "sponsor", "ts": now, "value": 15}]},
        )
        assert st == 200 and dup1["duplicate"] == ["dup_nowash_ev1"] and dup1["accepted"] == []
        _, apps_after_dup = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        ps_dup = next(s for s in apps_after_dup["sources"] if s["id"] == pay_id)
        assert ps_dup["state"] == "connected" and ps_dup["last_error"]["code"] == "unknown_field", ps_dup
        assert ps_dup["last_event_at"] == t_before_err, (t_before_err, ps_dup["last_event_at"])

        # A genuinely accepted event DOES clear error and advance last_event_at
        st, ok2 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": "dup_recover_01", "type": "sponsor", "ts": now, "value": 20}]},
        )
        assert st == 200 and ok2["accepted"] == ["dup_recover_01"]
        _, apps_recovered = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        ps_rec = next(s for s in apps_recovered["sources"] if s["id"] == pay_id)
        assert ps_rec["state"] == "connected" and ps_rec["last_error"] is None and ps_rec["last_event_at"] > t_before_err
        print("[PASS] duplicate_does_not_wash_last_error")

        # 6. Mixed batch (backlog + realtime) merged toast, realtime-only merged toast, and multi-test cap (1 card)
        _, seq_toast = _get_host_events(srv.base_url, 0)
        now_m = int(time.time())
        st, _ = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={
                "events": [
                    {"id": "mix_bl_ev_0001", "type": "sponsor", "ts": now_m - 900, "value": 10},
                    {"id": "mix_bl_ev_0002", "type": "unmatched_payment", "ts": now_m - 800, "value": 12},
                    {"id": "mix_rt_ev_0001", "type": "sponsor", "ts": now_m, "value": 15},
                    {"id": "mix_rt_ev_0002", "type": "sponsor", "ts": now_m, "value": 18},
                ]
            },
        )
        assert st == 200
        evs_mix, seq_toast = _get_host_events(srv.base_url, seq_toast)
        assert len(evs_mix) == 1, evs_mix
        assert evs_mix[0]["body"] == "收到 4 条新记录（含 2 条补收）（其中 1 条需要核对）", evs_mix[0]
        assert evs_mix[0]["badge_text"] == "需要核对"

        # 3 realtime events (0 backlog) -> "收到 3 条新记录"
        st, _ = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={
                "events": [
                    {"id": "rt_only_ev_001", "type": "sponsor", "ts": now_m, "value": 1},
                    {"id": "rt_only_ev_002", "type": "sponsor", "ts": now_m, "value": 2},
                    {"id": "rt_only_ev_003", "type": "sponsor", "ts": now_m, "value": 3},
                ]
            },
        )
        assert st == 200
        evs_rt, seq_toast = _get_host_events(srv.base_url, seq_toast)
        assert len(evs_rt) == 1 and evs_rt[0]["body"] == "收到 3 条新记录", evs_rt

        # 10 test events in 1 batch -> capped at 1 toast card
        st, t10 = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": [{"id": f"batch_test_{i:04d}", "type": "test", "ts": now_m} for i in range(10)]},
        )
        assert st == 200 and len(t10["accepted"]) == 10
        evs_t10, seq_toast = _get_host_events(srv.base_url, seq_toast)
        assert len(evs_t10) == 1 and evs_t10[0]["body"] == "试发成功", evs_t10
        print("[PASS] mixed_batch_and_test_toast_capping")

        # 7. Cross-second multi-batch (>50, e.g. 60 events in 2 batches >=1s apart) backlog_notice.count == 60
        _mgmt_json("PATCH", f"{srv.base_url}/api/apps/{pay_id}", body={"backlog_ack": True})
        past_60 = int(time.time()) - 1800
        batch_a = [{"id": f"xsec_bl_a_{i:04d}", "type": "sponsor", "ts": past_60, "value": 5} for i in range(35)]
        batch_b = [{"id": f"xsec_bl_b_{i:04d}", "type": "sponsor", "ts": past_60, "value": 5} for i in range(25)]
        st_a, res_a = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": batch_a},
        )
        assert st_a == 200 and len(res_a["accepted"]) == 35
        time.sleep(1.15)
        st_b, res_b = _http_json(
            "POST",
            f"{srv.base_url}/api/apps/{pay_id}/events",
            headers={"Authorization": f"Bearer {pay_key}"},
            body={"events": batch_b},
        )
        assert st_b == 200 and len(res_b["accepted"]) == 25
        _, apps_60 = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        ps_60 = next(s for s in apps_60["sources"] if s["id"] == pay_id)
        assert ps_60["backlog_notice"] is not None and ps_60["backlog_notice"]["count"] == 60, ps_60["backlog_notice"]
        print("[PASS] cross_second_backlog_notice_60")

        # 8. /api/health & /api/host/events app_unread_total & unread_total (revoked excluded)
        _, apps_u = _mgmt_json("GET", f"{srv.base_url}/api/apps")
        rev_sum = next(s for s in apps_u["sources"] if s["id"] == rev_id)
        assert rev_sum["status"] == "revoked" and rev_sum["unread"] == 0, rev_sum
        expected_app_unread = sum(s["unread"] for s in apps_u["sources"] if s["status"] != "revoked")
        assert expected_app_unread > 0

        st_h, health = _mgmt_json("GET", f"{srv.base_url}/api/health")
        assert st_h == 200 and health["app_unread_total"] == expected_app_unread, health
        assert health["unread_total"] == expected_app_unread, health

        st_he, host_ev = _mgmt_json("GET", f"{srv.base_url}/api/host/events?after={seq_toast}")
        assert st_he == 200 and host_ev["app_unread_total"] == expected_app_unread, host_ev
        assert host_ev["unread_total"] == expected_app_unread, host_ev
        seq_toast = int(host_ev["latest_seq"])

        # Mark task_id read -> unread drops by 1 (task_fail_val1)
        st_mr, _ = _mgmt_json("POST", f"{srv.base_url}/api/apps/{task_id}/read-all", body={})
        assert st_mr == 200
        _, health2 = _mgmt_json("GET", f"{srv.base_url}/api/health")
        assert health2["app_unread_total"] == expected_app_unread - 1, (expected_app_unread, health2)
        print("[PASS] health_and_host_app_unread_total_excludes_revoked")

        # 9. Multi-threaded concurrent writes with identical event_id -> exactly 1 DB row & 1 accepted
        conc_id = "ConcurrentEv_001"
        now_c = int(time.time())

        def _post_same(_idx: int) -> tuple[int, dict]:
            return _http_json(
                "POST",
                f"{srv.base_url}/api/apps/{task_id}/events",
                headers={"Authorization": f"Bearer {task_key}"},
                body={"events": [{"id": conc_id, "type": "task_done", "ts": now_c, "value": 42}]},
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(_post_same, range(8)))
        assert all(st_r == 200 for st_r, _ in results), results
        total_acc = sum(len(r["accepted"]) for _, r in results)
        total_dup = sum(len(r["duplicate"]) for _, r in results)
        assert total_acc == 1 and total_dup == 7, (total_acc, total_dup, results)
        conn = sqlite3.connect(str(data_dir / "perch.db"))
        try:
            row_cnt = conn.execute(
                "SELECT COUNT(*) FROM app_events WHERE source_id = ? AND event_id = ?",
                (task_id, conc_id),
            ).fetchone()[0]
            assert row_cnt == 1, row_cnt
        finally:
            conn.close()
        evs_conc, seq_toast = _get_host_events(srv.base_url, seq_toast)
        assert len(evs_conc) == 1, evs_conc
        print("[PASS] concurrent_same_id_single_insert")

        # 10. Direct ingest_events verifies key inside BEGIN IMMEDIATE (no TOCTOU bypass)
        st_rot, rot_res = _mgmt_json("POST", f"{srv.base_url}/api/apps/{task_id}/rotate-key", body={})
        assert st_rot == 200
        new_task_key = rot_res["key"]
        old_st, old_body = app_sources.ingest_events(
            task_id,
            {"events": [{"id": "toctou_old_key1", "type": "task_done", "ts": int(time.time()), "value": 5}]},
            bearer_key=task_key,
            db_path=data_dir / "perch.db",
        )
        assert old_st == 401 and old_body["error"] == "bad_key", (old_st, old_body)

        # 11. mock_app_sender.py: 401 stop + auto-resume on new key / --resume + NaN/Inf reject + multi-batch backoff + per-entry offline_fallback_min + 500 history cap
        q_nan = queue_dir / "q_nan.json"
        for bad_val in ("NaN", "inf", "-inf"):
            rc_bad, out_bad = _run_sender_cli(
                ["--queue", str(q_nan), "--template", "payments", "--emit", "sponsor", f"--value={bad_val}"]
            )
            assert rc_bad == 2 and out_bad.get("ok") is False, (bad_val, rc_bad, out_bad)

        # 401 stops sender; same bad key sends 0 batches; new valid key auto-resumes & delivers!
        q_401 = queue_dir / "q_401.json"
        _run_sender_cli(["--queue", str(q_401), "--template", "tasks", "--emit", "task_done", "--value", "30"])
        rc1, r401 = _run_sender_cli(
            [
                "--queue", str(q_401),
                "--url", f"{srv.base_url}/api/apps/{task_id}/events",
                "--key", task_key,  # rotated-out old key -> 401
                "--flush",
            ]
        )
        assert rc1 == 1 and r401["status"] == 401 and r401["stopped"] is True and r401["stop_reason"] == "bad_key", r401

        rc2, r401_again = _run_sender_cli(
            [
                "--queue", str(q_401),
                "--url", f"{srv.base_url}/api/apps/{task_id}/events",
                "--key", task_key,  # same bad key -> stays stopped, 0 HTTP batches
                "--flush",
            ]
        )
        assert rc2 == 1 and r401_again["stopped"] is True and r401_again["sent_batches"] == 0, r401_again

        # New key auto-resumes 401 stop and succeeds
        rc3, r401_resumed = _run_sender_cli(
            [
                "--queue", str(q_401),
                "--url", f"{srv.base_url}/api/apps/{task_id}/events",
                "--key", new_task_key,
                "--flush",
            ]
        )
        assert rc3 == 0 and r401_resumed["ok"] is True and len(r401_resumed["accepted"]) == 1, r401_resumed

        # Test --resume also clears 401 stop explicitly
        _run_sender_cli(["--queue", str(q_401), "--template", "tasks", "--emit", "task_done", "--value", "31"])
        _run_sender_cli(
            ["--queue", str(q_401), "--url", f"{srv.base_url}/api/apps/{task_id}/events", "--key", task_key, "--flush"]
        )
        rc_res, r_res = _run_sender_cli(
            [
                "--queue", str(q_401),
                "--url", f"{srv.base_url}/api/apps/{task_id}/events",
                "--key", task_key,
                "--resume",
                "--flush",
            ]
        )
        assert rc_res == 1 and r_res["sent_batches"] == 1 and r_res["status"] == 401, r_res

        # Multi-batch (>50 events, 60 total) network failure applies backoff to ALL 60 entries
        dead_port = _pick_port(18991, 18999)
        if dead_port == port:
            dead_port = port + 1
        q_mb = queue_dir / "q_multibatch.json"
        _run_sender_cli(["--queue", str(q_mb), "--template", "payments", "--emit", "sponsor", "--value", "1", "--count", "60"])
        st_mb = mock_app_sender.load_queue(q_mb)
        assert len(st_mb["pending"]) == 60
        now_sim = int(time.time())
        mb_r1 = mock_app_sender.flush_queue(
            st_mb,
            endpoint=f"http://127.0.0.1:{dead_port}/api/apps/{pay_id}/events",
            api_key=pay_key,
            timeout=1.0,
            backoff_base=10.0,
            now_override=now_sim,
        )
        assert mb_r1["ok"] is False and mb_r1["sent_batches"] == 1, mb_r1
        assert all(e["next_retry_at"] > now_sim for e in st_mb["pending"]), "Not all 60 entries backed off!"
        mb_r2 = mock_app_sender.flush_queue(
            st_mb,
            endpoint=f"http://127.0.0.1:{dead_port}/api/apps/{pay_id}/events",
            api_key=pay_key,
            timeout=1.0,
            backoff_base=10.0,
            now_override=now_sim + 1,
        )
        assert mb_r2["sent_batches"] == 0 and mb_r2.get("skipped") == "none_due", mb_r2

        # offline_fallback_min > 0: only old entry marked sender_notified=True, brand-new entry stays untouched!
        st_fb = mock_app_sender._default_state()
        old_e = mock_app_sender.enqueue_event(st_fb, event_type="sponsor", value=50, ts=now_sim - 700, event_id="fb_old_ev_0001")
        new_e = mock_app_sender.enqueue_event(st_fb, event_type="sponsor", value=60, ts=now_sim - 5, event_id="fb_new_ev_0001")
        old_e["created_at"] = now_sim - 700  # 11.6 min old (>= 10 min)
        new_e["created_at"] = now_sim - 5    # 5 sec old (< 10 min)
        fb_res = mock_app_sender.flush_queue(
            st_fb,
            endpoint=f"http://127.0.0.1:{dead_port}/api/apps/{pay_id}/events",
            api_key=pay_key,
            timeout=1.0,
            offline_fallback_min=10.0,
            now_override=now_sim,
        )
        assert fb_res["fallback_triggered"] == ["fb_old_ev_0001"], fb_res
        assert old_e["event"].get("sender_notified") is True
        assert not new_e["event"].get("sender_notified")

        # History cap at 500 on save_queue
        q_cap = queue_dir / "q_cap.json"
        st_cap = mock_app_sender._default_state()
        st_cap["delivered"] = [{"id": f"d_{i}", "status": "accepted", "at": now_sim} for i in range(650)]
        st_cap["rejected"] = [{"id": f"r_{i}", "reason": "bad_id", "at": now_sim} for i in range(620)]
        mock_app_sender.save_queue(q_cap, st_cap)
        reloaded_cap = mock_app_sender.load_queue(q_cap)
        assert len(reloaded_cap["delivered"]) == 500 and reloaded_cap["delivered"][0]["id"] == "d_150"
        assert len(reloaded_cap["rejected"]) == 500 and reloaded_cap["rejected"][0]["id"] == "r_120"
        print("[PASS] mock_sender_401_backoff_per_entry_fallback_and_cap")
    finally:
        srv.stop()


def test_app_access(work_dir: Path, port: int) -> None:
    """Same process profile across desktop restarts and standalone Web mode."""
    srv = IsolatedServer(work_dir / "access", work_dir / "access-secrets", port)
    base = srv.base_url
    session = secrets.token_hex(32)
    native = {"X-Perch-App-Session": session}
    desktop = {**PAGE_HEADERS, **native}

    def get(path, headers):
        status, result = _http_json("GET", base + path, headers=headers)
        assert status == 200 and session not in json.dumps(result)
        return result

    def hidden(headers):
        boot = get("/api/bootstrap", headers)
        assert not boot["app_sources_available"] and boot["app_sources"] == []
        assert get("/api/health", headers)["app_unread_total"] == 0
        host = get("/api/host/events", headers)
        assert host["app_unread_total"] == host["unread_total"] == 0
        assert all(e["category"] != "app" for e in host["events"])
        assert _http_json("GET", base + "/api/apps", headers=headers)[0] == 403

    try:
        srv.start(desktop_session=session)
        st, created = _http_json("POST", base + "/api/apps", headers=desktop,
                                 body={"name": "隔离来源", "template": "tasks"})
        assert st == 200 and session not in json.dumps(created)
        sid = created["source"]["id"]
        path = f"/api/apps/{sid}"
        sender = {"Authorization": "Bearer " + created["key"]}
        event = {"id": "only_this_event", "ts": int(time.time()), "type": "task_done"}
        st, result = _http_json("POST", base + path + "/events", headers=sender, body={"events": [event]})
        assert st == 200 and result["accepted"] == [event["id"]]
        public_id = get("/api/health", {})["instance_id"]
        for denied in ({}, PAGE_HEADERS, {**PAGE_HEADERS, **sender},
                       {**PAGE_HEADERS, "X-Perch-App-Session": public_id},
                       {**PAGE_HEADERS, "X-Perch-App-Session": created["key"]}):
            hidden(denied)
            for method, route in (("POST", "/api/apps"), ("GET", path + "/records"),
                                  ("PATCH", path), ("POST", path + "/test"), ("POST", path + "/rotate-key"),
                                  ("POST", path + "/read-all"), ("POST", path + "/revoke"), ("DELETE", path)):
                assert _http_json(method, base + route, headers=denied)[0] == 403
        assert _http_json("GET", base + "/api/apps", headers=native)[0] == 403
        assert get("/api/bootstrap", native)["app_sources"] == []
        assert get("/api/host/events", native)["events"][0]["app_source_id"] == sid
        assert get("/api/health", native)["app_unread_total"] == 1
        assert get(path + "/records", desktop)["records"][0]["event_id"] == event["id"]
        assert get("/api/bootstrap", desktop)["app_sources"][0]["unread"] == 1
        assert get("/api/apps", desktop)["sources"][0]["status"] == "active"
        assert _http_json("GET", base + "/api/apps", headers={**native, "Sec-Fetch-Site": "cross-site"})[0] == 403
        for hdrs, expected in ((PAGE_HEADERS, 0), (desktop, 1)):
            st, scan = _http_json("POST", base + "/api/scan-all", headers=hdrs, body={"sync_favs": False})
            assert st == 200 and len(scan["bootstrap"]["app_sources"]) == expected
        srv.stop()
        srv.start(desktop_session=secrets.token_hex(32))
        hidden(desktop)
        assert _http_json("POST", base + path + "/events", headers=sender,
                          body={"events": [event]})[1]["duplicate"] == [event["id"]]
        srv.stop()
        srv.start(desktop_session="")
        hidden(PAGE_HEADERS)
        srv.stop()
        srv.start()
        hidden({})
        assert get("/api/bootstrap", PAGE_HEADERS)["app_sources"][0]["id"] == sid
        assert get("/api/apps", PAGE_HEADERS)["sources"][0]["unread"] == 1
        print("[PASS] desktop_session_redaction_restart_and_standalone_web")
    finally:
        srv.stop()


def main() -> int:
    work_dir = ROOT / "data" / f"test-appsrc-{os.getpid()}-{secrets.token_hex(4)}"
    work_dir.mkdir(parents=True, exist_ok=True)
    port = _pick_port(18991, 18999)
    try:
        test_app_access(work_dir, port)
        test_case_9_legacy_upgrade_and_empty_state(work_dir, port)
        test_cases_1_to_8_and_10(work_dir, port)
        test_dev_seed_states(work_dir)
        test_hardening_edge_cases_and_concurrency(work_dir, port)
        print("\nALL_APP_SOURCE_TESTS_PASSED")
        return 0
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
