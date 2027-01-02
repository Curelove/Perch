"""Seed an isolated Perch data directory with simulated app-source states (no network)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perch import app_sources, db


def _default_live_data_dir() -> Path:
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (Path(local_app) / "Perch").resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "Perch").resolve()
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (Path(xdg) / "perch").resolve()


def _guard_isolated_dir(data_dir: Path) -> None:
    resolved = data_dir.resolve()
    live_dir = _default_live_data_dir()
    if resolved == live_dir or resolved.is_relative_to(live_dir):
        raise SystemExit(f"安全拦截：禁止向本机正在使用的 Perch 数据目录写入模拟数据：{resolved}")

    if (ROOT / "portable.flag").exists():
        portable_data = (ROOT / "data").resolve()
        if resolved == portable_data or resolved.is_relative_to(portable_data):
            raise SystemExit(f"安全拦截：当前目录含 portable.flag，禁止向便携模式正式数据目录写入模拟数据：{resolved}")

    if (resolved / "portable.flag").exists():
        raise SystemExit(f"安全拦截：目标目录含 portable.flag，禁止向便携模式正式目录写入模拟数据：{resolved}")

    for ancestor in resolved.parents:
        if (ancestor / "portable.flag").exists():
            portable_data = (ancestor / "data").resolve()
            if resolved == portable_data or resolved.is_relative_to(portable_data):
                raise SystemExit(
                    f"安全拦截：上级目录含 portable.flag，禁止向便携模式正式数据目录写入模拟数据：{resolved}"
                )
            break


def _clear_app_tables(db_path: Path) -> None:
    conn = db.get_conn(db_path)
    try:
        app_sources.init_tables(conn)
        conn.execute("DELETE FROM app_events")
        conn.execute("DELETE FROM app_sources")
        conn.execute("DELETE FROM meta WHERE key LIKE 'app_backlog_ack_rowid:%'")
        conn.commit()
    finally:
        conn.close()


def _ev(ev_type: str, ts: int, value: float | None = None, *, sender_notified: bool = False) -> dict:
    item: dict = {"id": "seed_" + secrets.token_hex(6), "type": ev_type, "ts": int(ts)}
    if value is not None:
        item["value"] = value
    if sender_notified:
        item["sender_notified"] = True
    return item


def seed_state(data_dir: Path, state_name: str) -> dict:
    _guard_isolated_dir(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    secret_dir = data_dir / "secrets"
    secret_dir.mkdir(parents=True, exist_ok=True)
    os.environ["PERCH_DATA_DIR"] = str(data_dir.resolve())
    os.environ["PERCH_SECRET_DIR"] = str(secret_dir.resolve())

    db_path = data_dir / "perch.db"
    db.init_db(db_path)
    _clear_app_tables(db_path)

    if state_name == "empty":
        return {"ok": True, "state": state_name, "data_dir": str(data_dir.resolve()), "sources": []}

    now = db.now_ts()
    pay = app_sources.create_source("收款助手（模拟）", "payments", db_path=db_path)["source"]
    task = app_sources.create_source("渲染任务（模拟）", "tasks", db_path=db_path)["source"]
    pay_id = pay["id"]
    task_id = task["id"]

    if state_name == "active":
        app_sources.ingest_events(
            pay_id,
            {
                "events": [
                    _ev("sponsor", now - 180, 30),
                    _ev("unmatched_payment", now - 90, 15.5),
                    _ev("sponsor", now - 60, 68),
                ]
            },
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
        app_sources.ingest_events(
            task_id,
            {
                "events": [
                    _ev("task_done", now - 240, 252),
                    _ev("task_failed", now - 120),
                ]
            },
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
    elif state_name == "backlog":
        offline_events = []
        for i in range(10):
            offline_events.append(_ev("sponsor", now - 7200 + i * 300, 10 + i * 5))
        offline_events.append(_ev("unmatched_payment", now - 2400, 28))
        offline_events.append(_ev("unmatched_payment", now - 1500, 42.5))
        app_sources.ingest_events(
            pay_id,
            {"events": offline_events},
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
        app_sources.ingest_events(
            task_id,
            {"events": [_ev("task_done", now - 300, 185)]},
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
    elif state_name == "error":
        # Simulate a rejected payload (contains disallowed text field) on payments source
        app_sources.ingest_events(
            pay_id,
            {"events": [{"id": "bad_" + secrets.token_hex(6), "type": "sponsor", "ts": now, "title": "不应传入的文案"}]},
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
        app_sources.ingest_events(
            task_id,
            {"events": [_ev("task_done", now - 120, 96)]},
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
    elif state_name == "revoked":
        app_sources.ingest_events(
            pay_id,
            {"events": [_ev("sponsor", now - 3600, 30), _ev("unmatched_payment", now - 1800, 12)]},
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
        app_sources.revoke_source(pay_id, db_path=db_path)
        app_sources.ingest_events(
            task_id,
            {"events": [_ev("task_done", now - 200, 142)]},
            skip_auth=True,
            mark_connected=True,
            db_path=db_path,
        )
    else:
        raise ValueError(f"不支持的演示状态：{state_name}")

    sources = app_sources.list_sources_summary(db_path=db_path)
    return {
        "ok": True,
        "state": state_name,
        "data_dir": str(data_dir.resolve()),
        "sources": [
            {
                "id": s["id"],
                "name": s["name"],
                "template": s["template"],
                "status": s["status"],
                "state": s["state"],
                "unread": s["unread"],
                "backlog_notice": s["backlog_notice"],
                "last_error": s["last_error"],
            }
            for s in sources
        ],
    }


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="向隔离 Perch 数据目录灌入本机应用提醒演示数据")
    parser.add_argument("--data-dir", required=True, help="隔离测试数据目录（严禁指向本机正式数据目录）")
    parser.add_argument(
        "--state",
        required=True,
        choices=("empty", "active", "backlog", "error", "revoked"),
        help="要构造的演示状态",
    )
    args = parser.parse_args(argv)
    summary = seed_state(Path(args.data_dir), args.state)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
