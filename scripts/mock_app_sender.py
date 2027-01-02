"""Simulated local application event sender for Perch (100% pure Python stdlib).

Maintains a local JSON retry queue with:
- Random event IDs generated via secrets (reused verbatim on retries)
- Exponential backoff on network errors or 5xx responses
- Deletes ONLY IDs returned in `accepted` or `duplicate`
- Records `rejected` IDs locally and never retries them
- Immediately stops sending on HTTP 403 (`source_revoked`)
- Optional offline fallback marker (`sender_notified: true`) after Perch stays unreachable
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from typing import Any

MAX_BATCH_EVENTS = 50
MAX_BODY_BYTES = 32 * 1024
MAX_HISTORY_RECORDS = 500

TEMPLATE_TYPES: dict[str, set[str]] = {
    "payments": {"sponsor", "unmatched_payment", "test"},
    "tasks": {"task_done", "task_failed", "test"},
}


def generate_event_id() -> str:
    return "ev_" + secrets.token_urlsafe(12)


def _key_fp(api_key: str) -> str:
    return hashlib.sha256(str(api_key or "").encode("utf-8")).hexdigest()[:16]


def _default_state() -> dict[str, Any]:
    return {
        "stopped": False,
        "stop_reason": "",
        "last_key_fp": "",
        "first_offline_at": None,
        "queue_next_retry_at": 0,
        "pending": [],
        "rejected": [],
        "delivered": [],
        "fallback_notified": [],
    }


def load_queue(queue_path: Path) -> dict[str, Any]:
    if not queue_path.exists():
        return _default_state()
    data = json.loads(queue_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return _default_state()
    base = _default_state()
    for k, v in base.items():
        if k not in data:
            data[k] = v
    return data


def _trim_history(state: dict[str, Any]) -> None:
    for key in ("delivered", "rejected", "fallback_notified"):
        items = state.get(key)
        if isinstance(items, list) and len(items) > MAX_HISTORY_RECORDS:
            state[key] = items[-MAX_HISTORY_RECORDS:]


def save_queue(queue_path: Path, state: dict[str, Any]) -> None:
    _trim_history(state)
    queue_path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8")
    tmp_path = queue_path.parent / f"{queue_path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, queue_path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def enqueue_event(
    state: dict[str, Any],
    *,
    event_type: str,
    value: float | None = None,
    ts: int | None = None,
    sender_notified: bool = False,
    event_id: str | None = None,
) -> dict[str, Any]:
    now = int(time.time())
    payload: dict[str, Any] = {
        "id": event_id or generate_event_id(),
        "type": event_type,
        "ts": now if ts is None else int(ts),
    }
    if value is not None:
        fv = float(value)
        if not math.isfinite(fv):
            raise ValueError("value 必须是有限数字，不能为 NaN 或 Inf")
        if fv == 0.0:
            fv = 0.0
        payload["value"] = int(fv) if fv.is_integer() else fv
    if sender_notified:
        payload["sender_notified"] = True

    entry: dict[str, Any] = {
        "event": payload,
        "created_at": now,
        "attempts": 0,
        "next_retry_at": 0,
        "last_error": "",
    }
    state["pending"].append(entry)
    return entry


def _build_batches(entries: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for entry in entries:
        candidate = cur + [entry]
        encoded = json.dumps({"events": [x["event"] for x in candidate]}, ensure_ascii=False).encode("utf-8")
        if cur and (len(candidate) > MAX_BATCH_EVENTS or len(encoded) > MAX_BODY_BYTES - 256):
            batches.append(cur)
            cur = [entry]
        else:
            cur = candidate
    if cur:
        batches.append(cur)
    return batches


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _post_events(endpoint: str, api_key: str, events: list[dict[str, Any]], timeout: float) -> tuple[int, dict[str, Any] | str]:
    # The sender is a local-only example. Do not follow redirects with a key.
    match = re.fullmatch(r"http://(?:127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?"
                         r"/api/apps/[A-Za-z0-9_-]+/events", endpoint, re.ASCII | re.I)
    if not match or not 1 <= int(match[1] or 80) <= 65535:
        return 400, {"error": "仅支持 Perch 本机事件接收地址"}
    raw = json.dumps({"events": events}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=raw,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "PerchMockSender/0.1",
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            body = resp.read(200_000).decode("utf-8", errors="replace")
            return resp.status, json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as exc:
        body = exc.read(200_000).decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except Exception:
            return exc.code, body


def _apply_offline_fallback(state: dict[str, Any], now: int, fallback_min: float | None) -> list[str]:
    if fallback_min is None:
        return []
    if state.get("first_offline_at") is None:
        state["first_offline_at"] = now
    threshold_sec = float(fallback_min) * 60.0
    triggered: list[str] = []
    for entry in state["pending"]:
        ev = entry["event"]
        if ev.get("type") == "test" or ev.get("sender_notified"):
            continue
        created_at = int(entry.get("created_at") or now)
        if (now - created_at) < threshold_sec:
            continue
        ev["sender_notified"] = True
        triggered.append(ev["id"])
        state["fallback_notified"].append({"id": ev["id"], "type": ev.get("type"), "at": now})
    _trim_history(state)
    return triggered


def _apply_backoff_all_pending(
    state: dict[str, Any],
    *,
    now: int,
    backoff_base: float,
    backoff_max: float,
    error_msg: str,
) -> None:
    max_next = now + 1
    for entry in state["pending"]:
        attempts = int(entry.get("attempts") or 0) + 1
        delay = min(backoff_max, backoff_base * (2 ** (attempts - 1)))
        next_at = now + (int(round(delay)) if delay >= 1 else 1)
        entry["attempts"] = attempts
        entry["next_retry_at"] = next_at
        entry["backoff_sec"] = delay
        entry["last_error"] = error_msg[:200]
        if next_at > max_next:
            max_next = next_at
    state["queue_next_retry_at"] = max_next


def flush_queue(
    state: dict[str, Any],
    *,
    endpoint: str,
    api_key: str,
    timeout: float = 5.0,
    backoff_base: float = 2.0,
    backoff_max: float = 300.0,
    force_due: bool = False,
    resume: bool = False,
    offline_fallback_min: float | None = None,
    now_override: int | None = None,
) -> dict[str, Any]:
    if state.get("stopped"):
        reason = str(state.get("stop_reason") or "source_revoked")
        if reason == "bad_key" and (
            resume or (api_key and state.get("last_key_fp") and _key_fp(api_key) != state.get("last_key_fp"))
        ):
            state["stopped"] = False
            state["stop_reason"] = ""
            state["last_key_fp"] = ""
            state["queue_next_retry_at"] = 0
        else:
            return {
                "ok": False,
                "stopped": True,
                "stop_reason": reason,
                "sent_batches": 0,
                "accepted": [],
                "duplicate": [],
                "rejected": [],
                "pending_count": len(state["pending"]),
                "fallback_triggered": [],
            }

    now = int(time.time()) if now_override is None else int(now_override)
    if not force_due and int(state.get("queue_next_retry_at") or 0) > now:
        return {
            "ok": True,
            "stopped": False,
            "sent_batches": 0,
            "skipped": "none_due",
            "accepted": [],
            "duplicate": [],
            "rejected": [],
            "pending_count": len(state["pending"]),
            "fallback_triggered": [],
        }

    due_entries = [e for e in state["pending"] if force_due or int(e.get("next_retry_at") or 0) <= now]
    if not due_entries:
        return {
            "ok": True,
            "stopped": False,
            "sent_batches": 0,
            "skipped": "none_due",
            "accepted": [],
            "duplicate": [],
            "rejected": [],
            "pending_count": len(state["pending"]),
            "fallback_triggered": [],
        }

    batches = _build_batches(due_entries)
    all_accepted: list[str] = []
    all_duplicate: list[str] = []
    all_rejected: list[dict[str, Any]] = []
    fallback_triggered: list[str] = []
    sent_batches = 0
    network_error = ""
    http_status = 0

    for batch in batches:
        payload_events = [e["event"] for e in batch]
        sent_batches += 1
        try:
            status, body = _post_events(endpoint, api_key, payload_events, timeout=timeout)
            http_status = status
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            network_error = str(exc)
            fallback_triggered.extend(_apply_offline_fallback(state, now, offline_fallback_min))
            _apply_backoff_all_pending(
                state,
                now=now,
                backoff_base=backoff_base,
                backoff_max=backoff_max,
                error_msg=network_error,
            )
            break

        if status == 401:
            state["stopped"] = True
            state["stop_reason"] = "bad_key"
            state["last_key_fp"] = _key_fp(api_key)
            for entry in batch:
                entry["attempts"] = int(entry.get("attempts") or 0) + 1
                entry["last_error"] = "HTTP 401: bad_key"
            return {
                "ok": False,
                "status": 401,
                "stopped": True,
                "stop_reason": "bad_key",
                "sent_batches": sent_batches,
                "accepted": all_accepted,
                "duplicate": all_duplicate,
                "rejected": all_rejected,
                "pending_count": len(state["pending"]),
                "fallback_triggered": fallback_triggered,
            }

        if status == 403:
            state["stopped"] = True
            err_code = body.get("error") if isinstance(body, dict) else "source_revoked"
            state["stop_reason"] = str(err_code or "source_revoked")
            return {
                "ok": False,
                "status": 403,
                "stopped": True,
                "stop_reason": state["stop_reason"],
                "sent_batches": sent_batches,
                "accepted": all_accepted,
                "duplicate": all_duplicate,
                "rejected": all_rejected,
                "pending_count": len(state["pending"]),
                "fallback_triggered": fallback_triggered,
            }

        if status >= 500:
            network_error = f"HTTP {status}"
            fallback_triggered.extend(_apply_offline_fallback(state, now, offline_fallback_min))
            _apply_backoff_all_pending(
                state,
                now=now,
                backoff_base=backoff_base,
                backoff_max=backoff_max,
                error_msg=network_error,
            )
            break

        if status != 200 or not isinstance(body, dict):
            # Non-retryable 4xx (e.g. 400/404): leave pending untouched except recording error
            err_msg = body.get("message") or body.get("error") if isinstance(body, dict) else str(body)[:200]
            for entry in batch:
                entry["attempts"] = int(entry.get("attempts") or 0) + 1
                entry["last_error"] = f"HTTP {status}: {err_msg}"
            return {
                "ok": False,
                "status": status,
                "stopped": False,
                "error": f"HTTP {status}: {err_msg}",
                "sent_batches": sent_batches,
                "accepted": all_accepted,
                "duplicate": all_duplicate,
                "rejected": all_rejected,
                "pending_count": len(state["pending"]),
                "fallback_triggered": fallback_triggered,
            }

        # Success HTTP 200: reset offline timer & queue backoff, reconcile exact IDs
        state["first_offline_at"] = None
        state["queue_next_retry_at"] = 0
        accepted_ids = set(body.get("accepted") or [])
        duplicate_ids = set(body.get("duplicate") or [])
        rejected_items = list(body.get("rejected") or [])
        rejected_ids = {str(r.get("id") or "") for r in rejected_items}

        all_accepted.extend(str(x) for x in (body.get("accepted") or []))
        all_duplicate.extend(str(x) for x in (body.get("duplicate") or []))
        all_rejected.extend(rejected_items)

        new_pending: list[dict[str, Any]] = []
        for entry in state["pending"]:
            eid = str(entry["event"].get("id") or "")
            if eid in accepted_ids:
                state["delivered"].append({"id": eid, "status": "accepted", "at": now})
            elif eid in duplicate_ids:
                state["delivered"].append({"id": eid, "status": "duplicate", "at": now})
            elif eid in rejected_ids:
                reason = next((r.get("reason", "") for r in rejected_items if str(r.get("id") or "") == eid), "")
                state["rejected"].append({"id": eid, "event": entry["event"], "reason": reason, "at": now})
            else:
                new_pending.append(entry)
        state["pending"] = new_pending
        _trim_history(state)

    return {
        "ok": not network_error,
        "status": http_status,
        "stopped": False,
        "error": network_error or None,
        "sent_batches": sent_batches,
        "accepted": all_accepted,
        "duplicate": all_duplicate,
        "rejected": all_rejected,
        "pending_count": len(state["pending"]),
        "fallback_triggered": fallback_triggered,
    }


def _resolve_endpoint(args: argparse.Namespace) -> str:
    if args.url:
        return args.url.strip()
    if args.base_url and args.source_id:
        return f"{args.base_url.rstrip('/')}/api/apps/{args.source_id}/events"
    return ""


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Perch 本机应用提醒 · 模拟发件方（纯标准库）")
    parser.add_argument("--queue", default="data/mock_sender_queue.json", help="本地 JSON 待发队列路径")
    parser.add_argument("--url", default="", help="完整接收地址，如 http://127.0.0.1:18991/api/apps/app_xxx/events")
    parser.add_argument("--base-url", default="", help="Perch 服务地址，配合 --source-id 使用")
    parser.add_argument("--source-id", default="", help="来源编号，如 app_xxxxxxxxxx")
    parser.add_argument("--key", default="", help="来源密钥（也可通过环境变量 PERCH_APP_KEY 传入）")
    parser.add_argument("--template", choices=("payments", "tasks"), default="payments", help="应用类型模板")
    parser.add_argument("--emit", action="append", default=[], help="入队事件类型（可重复传入）")
    parser.add_argument("--value", type=float, default=None, help="事件数值（金额或秒数）")
    parser.add_argument("--count", type=int, default=1, help="每种 --emit 入队条数")
    parser.add_argument("--ts", type=int, default=None, help="覆盖事件 Unix 秒时间戳（模拟离线事件）")
    parser.add_argument("--event-id", default="", help="指定事件 id（仅单条调试/幂等测试用）")
    parser.add_argument("--sender-notified", action="store_true", help="标记发件方已自行弹过提醒")
    parser.add_argument("--flush", action="store_true", help="尝试发送队列中已到重试时间的事件")
    parser.add_argument("--force-due", action="store_true", help="忽略退避计时器立即重试")
    parser.add_argument("--resume", action="store_true", help="解除因 401 密钥失效导致的停发状态")
    parser.add_argument("--backoff-base", type=float, default=2.0, help="指数退避基础秒数")
    parser.add_argument("--backoff-max", type=float, default=300.0, help="指数退避上限秒数")
    parser.add_argument("--offline-fallback-min", type=float, default=None, help="离线超过 N 分钟后标记回退提醒")
    parser.add_argument("--timeout", type=float, default=5.0, help="HTTP 超时秒数")
    parser.add_argument("--status", action="store_true", help="查看当前待发队列状态")
    parser.add_argument("--raw", action="store_true", help="允许入队非模板类型（用于异常测试）")
    args = parser.parse_args(argv)

    if args.value is not None and not math.isfinite(args.value):
        print(json.dumps({"ok": False, "error": "参数 --value 必须是有限数字，不能为 NaN 或 Inf"}, ensure_ascii=False))
        return 2
    for opt_name, opt_val in (
        ("--backoff-base", args.backoff_base),
        ("--backoff-max", args.backoff_max),
        ("--offline-fallback-min", args.offline_fallback_min),
        ("--timeout", args.timeout),
    ):
        if opt_val is not None and not math.isfinite(opt_val):
            print(json.dumps({"ok": False, "error": f"参数 {opt_name} 必须是有限数字"}, ensure_ascii=False))
            return 2

    queue_path = Path(args.queue)
    state = load_queue(queue_path)
    enqueued_ids: list[str] = []

    if args.emit:
        allowed = TEMPLATE_TYPES[args.template]
        for ev_type in args.emit:
            if not args.raw and ev_type not in allowed:
                print(json.dumps({"ok": False, "error": f"模板 {args.template} 不支持事件类型：{ev_type}"}, ensure_ascii=False))
                return 2
            for idx in range(max(1, args.count)):
                custom_id = args.event_id if (args.event_id and len(args.emit) == 1 and idx == 0) else None
                entry = enqueue_event(
                    state,
                    event_type=ev_type,
                    value=args.value,
                    ts=args.ts,
                    sender_notified=bool(args.sender_notified),
                    event_id=custom_id,
                )
                enqueued_ids.append(entry["event"]["id"])
        save_queue(queue_path, state)

    if args.flush:
        endpoint = _resolve_endpoint(args)
        api_key = args.key or os.environ.get("PERCH_APP_KEY", "")
        if not endpoint or not api_key:
            print(json.dumps({"ok": False, "error": "使用 --flush 时需要 --url（或 --base-url + --source-id）与 --key（或 PERCH_APP_KEY）"}, ensure_ascii=False))
            return 2
        result = flush_queue(
            state,
            endpoint=endpoint,
            api_key=api_key,
            timeout=args.timeout,
            backoff_base=args.backoff_base,
            backoff_max=args.backoff_max,
            force_due=bool(args.force_due),
            resume=bool(args.resume),
            offline_fallback_min=args.offline_fallback_min,
        )
        save_queue(queue_path, state)
        result["enqueued"] = enqueued_ids
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1

    if args.status or args.emit:
        print(
            json.dumps(
                {
                    "ok": True,
                    "queue": str(queue_path),
                    "stopped": state["stopped"],
                    "stop_reason": state["stop_reason"],
                    "enqueued": enqueued_ids,
                    "pending_count": len(state["pending"]),
                    "rejected_count": len(state["rejected"]),
                    "delivered_count": len(state["delivered"]),
                    "fallback_count": len(state["fallback_notified"]),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
