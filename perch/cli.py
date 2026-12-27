"""Perch CLI entrypoint: serve, poll, import legacy radar.db, and offline self-test."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

# Ensure project root is importable when launched via embedded python
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from perch import auth, db, network, notifiers, scanner, server


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Perch — B站蹲更雷达 CLI")
    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="启动本地 Web 服务与内置后台定时巡检")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=18968)
    p_serve.add_argument("--no-scheduler", action="store_true")

    p_poll = sub.add_parser("poll", help="执行一次巡检并分发通知")
    p_poll.add_argument("--due", action="store_true")
    p_poll.add_argument("--no-fav-sync", action="store_true")

    p_imp = sub.add_parser("import-legacy", help="无损导入旧版 B站蹲更雷达 radar.db")
    p_imp.add_argument("legacy_db", help="旧版 radar.db 路径")

    sub.add_parser("status", help="查看当前状态")

    args = parser.parse_args()
    if args.cmd == "serve" or args.cmd is None:
        return server.run_server(
            host=getattr(args, "host", "127.0.0.1"),
            port=getattr(args, "port", 18968),
            no_scheduler=getattr(args, "no_scheduler", False),
        )

    db.init_db()
    st = db.get_settings()
    network.configure_network(
        mode=str(st.get("network_mode") or "system"),
        custom_proxy=str(st.get("custom_proxy") or ""),
    )

    if args.cmd == "status":
        print(
            json.dumps(
                {
                    "ok": True,
                    "auth": auth.check_auth_status(),
                    "targets": len(db.list_targets_with_counts()),
                    "channels": db.list_notify_channels(),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.cmd == "import-legacy":
        res = db.import_legacy_radar_db(Path(args.legacy_db))
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "poll":
        p_res = scanner.poll_all_watching(
            trigger="cli",
            only_due=bool(args.due),
            sync_favs=not bool(args.no_fav_sync),
        )
        n_res = notifiers.flush_pending_notifications()
        print(json.dumps({"poll": p_res, "notify": n_res}, ensure_ascii=False, indent=2))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
