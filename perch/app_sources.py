"""Local application reminder sources, event ingestion, and management API (pure Python stdlib)."""

from __future__ import annotations

import hashlib
import hmac
import json
import math
from pathlib import Path
import re
import secrets
import sqlite3
from typing import Any

from perch import db, notifiers

MAX_BODY_BYTES = 32 * 1024  # 32 KB
MAX_BATCH_EVENTS = 50
MAX_VALUE_ABS = 1e9
MAX_VALUE_ABS_INT = int(MAX_VALUE_ABS)
TS_PAST_LIMIT_SEC = 30 * 86400
TS_FUTURE_LIMIT_SEC = 300
BACKLOG_THRESHOLD_SEC = 300

EVENT_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{8,64}\Z")
_CONTENT_LENGTH_RE = re.compile(r"\A[0-9]{1,10}\Z")
_LOCAL_HOST = re.compile(r"(?:127\.0\.0\.1|localhost|\[::1\])(?::([0-9]{1,5}))?", re.ASCII | re.I)
SOURCE_ID_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
ALLOWED_EVENT_FIELDS = frozenset({"id", "type", "ts", "value", "sender_notified"})
ALLOWED_ACTIONS = frozenset({"toast", "record", "ignore"})

TEMPLATES: dict[str, dict[str, Any]] = {
    "payments": {
        "id": "payments",
        "name": "收款与赞助",
        "badge": "收款提醒",
        "events": [
            {
                "type": "sponsor",
                "label": "收到方案赞助",
                "value_desc": "金额（元，最多 2 位小数）",
                "has_min_value": True,
                "default_action": "toast",
                "default_min_value": 0,
                "badge": "收款提醒",
            },
            {
                "type": "unmatched_payment",
                "label": "有一笔付款没对上方案",
                "value_desc": "金额（元）",
                "has_min_value": True,
                "default_action": "toast",
                "default_min_value": 0,
                "badge": "需要核对",
            },
        ],
    },
    "tasks": {
        "id": "tasks",
        "name": "任务与进度",
        "badge": "任务提醒",
        "events": [
            {
                "type": "task_done",
                "label": "任务完成",
                "value_desc": "用时（秒，可省略）",
                "has_min_value": False,
                "default_action": "toast",
                "badge": "任务提醒",
            },
            {
                "type": "task_failed",
                "label": "任务没完成",
                "value_desc": "无",
                "has_min_value": False,
                "default_action": "toast",
                "badge": "任务提醒",
            },
        ],
    },
}

ERROR_TEXTS: dict[str, str] = {
    "bad_key": "密钥不对",
    "unknown_type": "事件类型不在允许范围",
    "unknown_field": "带了不允许的内容",
    "bad_ts": "时间不对",
    "bad_id": "编号格式不对",
    "bad_value": "数值不对",
    "bad_request": "请求格式不对或体积过大",
}

DELIVERY_TEXTS: dict[str, str] = {
    "toast": "桌面提醒",
    "record": "只记录",
    "muted": "免打扰期间收到",
    "paused": "暂停期间收到",
    "sender": "应用已自己提醒",
    "ignored": "已忽略",
    "test": "试发",
}


def init_tables(conn: sqlite3.Connection) -> None:
    """Create app_sources and app_events tables idempotently without touching existing tables."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS app_sources (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            template TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            key_hash TEXT NOT NULL DEFAULT '',
            rules_json TEXT NOT NULL DEFAULT '{}',
            created_at INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL DEFAULT 0,
            revoked_at INTEGER NOT NULL DEFAULT 0,
            last_event_at INTEGER NOT NULL DEFAULT 0,
            last_error_code TEXT NOT NULL DEFAULT '',
            last_error_at INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS app_events (
            source_id TEXT NOT NULL,
            event_id TEXT NOT NULL,
            type TEXT NOT NULL,
            value REAL,
            event_ts INTEGER NOT NULL,
            received_at INTEGER NOT NULL,
            delivery TEXT NOT NULL,
            is_backlog INTEGER NOT NULL DEFAULT 0,
            is_read INTEGER NOT NULL DEFAULT 0,
            UNIQUE(source_id, event_id),
            FOREIGN KEY (source_id) REFERENCES app_sources(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_app_events_source_time
            ON app_events(source_id, received_at DESC);
        """
    )


def list_templates() -> list[dict[str, Any]]:
    return [
        {
            "id": tpl["id"],
            "name": tpl["name"],
            "badge": tpl["badge"],
            "events": [dict(ev) for ev in tpl["events"]],
        }
        for tpl in TEMPLATES.values()
    ]


def _event_spec(template_id: str, event_type: str) -> dict[str, Any] | None:
    tpl = TEMPLATES.get(template_id)
    if not tpl:
        return None
    for ev in tpl["events"]:
        if ev["type"] == event_type:
            return ev
    return None


def _hash_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def _generate_source_id(conn: sqlite3.Connection) -> str:
    for _ in range(16):
        cand = "app_" + "".join(secrets.choice(SOURCE_ID_ALPHABET) for _ in range(10))
        if not conn.execute("SELECT 1 FROM app_sources WHERE id = ?", (cand,)).fetchone():
            return cand
    raise RuntimeError("生成应用编号失败")


def _generate_api_key() -> str:
    return "pk_" + secrets.token_urlsafe(32)


def default_rules(template_id: str) -> dict[str, Any]:
    tpl = TEMPLATES.get(template_id)
    if not tpl:
        raise ValueError("不支持的应用类型")
    out: dict[str, Any] = {}
    for ev in tpl["events"]:
        entry: dict[str, Any] = {"action": ev["default_action"]}
        if ev.get("has_min_value"):
            entry["min_value"] = 0
        out[ev["type"]] = entry
    return out


def validate_and_normalize_rules(template_id: str, raw_rules: Any, base_rules: dict[str, Any] | None = None) -> dict[str, Any]:
    tpl = TEMPLATES.get(template_id)
    if not tpl:
        raise ValueError("不支持的应用类型")

    result = default_rules(template_id)
    if isinstance(base_rules, dict):
        for ev in tpl["events"]:
            et = ev["type"]
            prev = base_rules.get(et)
            if isinstance(prev, dict):
                if prev.get("action") in ALLOWED_ACTIONS:
                    result[et]["action"] = prev["action"]
                if ev.get("has_min_value") and "min_value" in prev:
                    result[et]["min_value"] = prev["min_value"]

    if raw_rules is None:
        return result
    if not isinstance(raw_rules, dict):
        raise ValueError("处理方式格式不对")

    allowed_types = {ev["type"] for ev in tpl["events"]}
    allowed_top_keys = allowed_types | {"min_value"}
    unknown_top = set(raw_rules.keys()) - allowed_top_keys
    if unknown_top:
        raise ValueError("包含不支持的事件处理项")

    # Optional separate min_value map: {"min_value": {"sponsor": 10}}
    top_min_map = raw_rules.get("min_value")
    if top_min_map is not None:
        if not isinstance(top_min_map, dict):
            raise ValueError("金额下限格式不对")
        for k, v in top_min_map.items():
            ev = _event_spec(template_id, str(k))
            if not ev or not ev.get("has_min_value"):
                raise ValueError("不支持为该事件设置金额下限")
            result[ev["type"]]["min_value"] = _validate_min_value(v)

    for ev in tpl["events"]:
        et = ev["type"]
        if et not in raw_rules:
            continue
        item = raw_rules[et]
        if not isinstance(item, dict):
            raise ValueError("事件处理选项格式不对")
        allowed_item_keys = {"action", "min_value"} if ev.get("has_min_value") else {"action"}
        if set(item.keys()) - allowed_item_keys:
            raise ValueError("处理选项包含不支持的字段")
        if "action" in item:
            act = item["action"]
            if not isinstance(act, str) or act not in ALLOWED_ACTIONS:
                raise ValueError("处理方式只能选择弹出提醒、只记录或忽略")
            result[et]["action"] = act
        if ev.get("has_min_value") and "min_value" in item:
            result[et]["min_value"] = _validate_min_value(item["min_value"])

    return result


def _ensure_tables(conn: sqlite3.Connection) -> None:
    row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM sqlite_master WHERE type='table' AND name IN ('app_sources', 'app_events')"
    ).fetchone()
    if row and int(row["cnt"] or 0) == 2:
        return
    init_tables(conn)


def _parse_finite_number(raw: Any) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if isinstance(raw, int) and abs(raw) > MAX_VALUE_ABS_INT:
        return None
    try:
        fv = float(raw)
    except (OverflowError, ValueError, TypeError):
        return None
    if not math.isfinite(fv) or abs(fv) > MAX_VALUE_ABS:
        return None
    if fv == 0.0:
        fv = 0.0
    return fv


def _validate_min_value(raw: Any) -> float | int:
    if raw is None or raw == "":
        return 0
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        raise ValueError("金额下限必须是数字")
    val = _parse_finite_number(raw)
    if val is None or val < 0:
        raise ValueError("金额下限超出合理范围")
    rounded = round(val, 2)
    if rounded == 0.0:
        rounded = 0.0
    return int(rounded) if rounded == int(rounded) else rounded


def _parse_rules_json(template_id: str, rules_json: str) -> dict[str, Any]:
    try:
        parsed = json.loads(rules_json or "{}")
        return validate_and_normalize_rules(template_id, parsed)
    except Exception:
        return default_rules(template_id)


def format_duration_zh(seconds: float) -> str:
    total = int(round(max(0.0, seconds)))
    if total == 0:
        return "用时 0 秒"
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if hours:
        parts.append(f"{hours} 小时")
    if minutes:
        parts.append(f"{minutes} 分")
    if secs or not parts:
        parts.append(f"{secs} 秒")
    return "用时 " + " ".join(parts)


def format_value_text(template_id: str, event_type: str, value: float | None) -> str:
    if value is None or event_type in ("test", "task_failed"):
        return ""
    if template_id == "payments":
        if value < 0:
            return f"-¥{abs(value):.2f}"
        return f"¥{value:.2f}"
    if template_id == "tasks" and event_type == "task_done":
        if value < 0:
            return ""
        return format_duration_zh(value)
    return ""


def event_label(template_id: str, event_type: str) -> str:
    if event_type == "test":
        return "试发成功"
    spec = _event_spec(template_id, event_type)
    return spec["label"] if spec else event_type


def format_event_body(template_id: str, event_type: str, value: float | None) -> str:
    label = event_label(template_id, event_type)
    vtext = format_value_text(template_id, event_type, value)
    return f"{label} · {vtext}" if vtext else label


def build_agent_text(
    *,
    base_url: str,
    source_id: str,
    source_name: str,
    template_id: str,
    api_key: str,
) -> str:
    tpl = TEMPLATES[template_id]
    endpoint = f"{base_url.rstrip('/')}/api/apps/{source_id}/events"
    type_lines = []
    for ev in tpl["events"]:
        type_lines.append(f"  - {ev['type']}（{ev['label']}，value：{ev['value_desc']}）")
    type_lines.append("  - test（试发，用于验证连接）")
    types_block = "\n".join(type_lines)

    return (
        "来源由用户在 Perch 中添加。Agent 请只向下方接收地址发送事件，不要注册来源或调用管理接口。"
        "请仅在本机保存密钥，不要把它写进日志、仓库或外部服务。权限边界见 SECURITY.md。\n"
        f"请把以下信息配置到「{source_name}」或交给本地 Agent，用来向 Perch 发送桌面提醒事件：\n"
        "\n"
        f"- 接收地址：POST {endpoint}\n"
        f"- 来源编号：{source_id}\n"
        f"- 来源密钥：{api_key}\n"
        f"- 请求头：Authorization: Bearer {api_key}\n"
        "- 请求格式：Content-Type: application/json\n"
        "\n"
        "【允许的事件类型】\n"
        f"{types_block}\n"
        "\n"
        "【请求体与字段规则】\n"
        '请求体必须是 JSON 对象 {"events": [...]}，单次最多 50 条，整体不超过 32 KB。\n'
        "每条事件只允许以下 5 个字段（不要发送任何文字内容、标题、链接、路径、命令或代码，多发任意字段都会被拒收）：\n"
        "- id（必填）：8–64 位随机字母/数字/下划线/短横线，事件产生时生成，重试时原样复用；不要放订单号或用户号。\n"
        "- type（必填）：上面列出的允许类型之一，或 test。\n"
        "- ts（必填）：事件发生的 Unix 秒整数（允许范围：30 天前到 5 分钟后）。\n"
        "- value（选填）：有限非负数字，不超过 1e9（收款金额按 2 位小数存储与比较；task_failed 和 test 不使用数值）。\n"
        "- sender_notified（选填）：布尔值；仅当 Perch 长时间离线、应用已自行弹过回退提醒，事后补发时传 true。\n"
        "\n"
        "【重试与单渠道约定】\n"
        "1. 收到 HTTP 200 后，只把响应里 accepted 和 duplicate 中的 id 从本地待发队列删除。\n"
        "2. rejected 中的条目不要重试，记在本地日志即可；网络连不上或 5xx 保留在本地队列并指数退避重试。\n"
        "3. 收到 HTTP 401（密钥不对）停止发送，请用户在 Perch 里重新生成密钥后再配置。\n"
        "4. 收到 HTTP 403（来源已撤销）必须立即停止发送，不要再重试。\n"
        "5. Perch 确认收下后，发件方不要再为同一条事件自己弹提醒；只有 Perch 长时间连不上（建议不少于 10 分钟）时才由发件方弹一次回退提醒，补发时带 sender_notified: true。\n"
        "\n"
        "【试发示例（Python 标准库）】\n"
        "python -c \"import json,secrets,time,http.client; "
        f"conn=http.client.HTTPConnection('{base_url.removeprefix('http://').rstrip('/')}',timeout=5); "
        f"conn.request('POST','/api/apps/{source_id}/events', "
        "body=json.dumps({'events':[{'id':'t_'+secrets.token_hex(6),'type':'test','ts':int(time.time())}]}).encode(), "
        f"headers={{'Authorization':'Bearer {api_key}','Content-Type':'application/json'}}); "
        "print(conn.getresponse().read().decode())\"\n"
        "\n"
        "【试发示例（PowerShell）】\n"
        "如果系统代理没有绕过本机地址，请使用上面的 Python 直连示例。\n"
        f'Invoke-RestMethod -MaximumRedirection 0 -Method Post -Uri "{endpoint}" -Headers @{{Authorization="Bearer {api_key}"}} -ContentType "application/json" '
        '-Body (@{events=@(@{id=("t_"+[guid]::NewGuid().ToString("N").Substring(0,12));type="test";ts=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds()})} | ConvertTo-Json -Depth 4 -Compress)\n'
    )


def _backlog_ack_meta_key(source_id: str) -> str:
    return f"app_backlog_ack_rowid:{source_id}"


def _get_backlog_ack_rowid(conn: sqlite3.Connection, source_id: str) -> int:
    row = conn.execute(
        "SELECT value FROM meta WHERE key = ?",
        (_backlog_ack_meta_key(source_id),),
    ).fetchone()
    if not row:
        return 0
    try:
        return max(0, int(row["value"]))
    except (TypeError, ValueError):
        return 0


def _compute_backlog_notice(conn: sqlite3.Connection, source_id: str) -> dict[str, int] | None:
    ack_rowid = _get_backlog_ack_rowid(conn, source_id)
    row = conn.execute(
        """
        SELECT COUNT(*) AS cnt, MAX(received_at) AS latest_at
        FROM app_events
        WHERE source_id = ? AND rowid > ? AND is_backlog = 1 AND delivery NOT IN ('ignored', 'test')
        """,
        (source_id, ack_rowid),
    ).fetchone()
    if not row:
        return None
    cnt = int(row["cnt"] or 0)
    latest_at = int(row["latest_at"] or 0)
    return {"count": cnt, "at": latest_at} if cnt > 0 and latest_at > 0 else None


def get_app_unread_total(db_path: Path | None = None) -> int:
    conn = db.get_conn(db_path)
    try:
        _ensure_tables(conn)
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM app_events e
            JOIN app_sources s ON s.id = e.source_id
            WHERE s.status != 'revoked'
              AND e.is_read = 0
              AND e.delivery NOT IN ('ignored', 'test')
            """
        ).fetchone()
        return int((row["cnt"] if row else 0) or 0)
    finally:
        conn.close()


def _row_to_source_summary(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    sid = str(row["id"])
    tpl_id = str(row["template"])
    tpl = TEMPLATES.get(tpl_id)
    unread_row = conn.execute(
        """
        SELECT
            SUM(CASE WHEN is_read = 0 AND delivery NOT IN ('ignored', 'test') THEN 1 ELSE 0 END) AS unread_cnt,
            SUM(CASE WHEN is_backlog = 1 AND delivery NOT IN ('ignored', 'test') THEN 1 ELSE 0 END) AS backlog_cnt,
            MAX(CASE WHEN is_backlog = 1 AND delivery NOT IN ('ignored', 'test') THEN received_at ELSE 0 END) AS backlog_latest_at,
            SUM(CASE WHEN delivery != 'ignored' THEN 1 ELSE 0 END) AS total_cnt
        FROM app_events
        WHERE source_id = ?
        """,
        (sid,),
    ).fetchone()
    status = str(row["status"] or "active")
    unread = 0 if status == "revoked" else int((unread_row["unread_cnt"] if unread_row else 0) or 0)
    backlog_count = int((unread_row["backlog_cnt"] if unread_row else 0) or 0)
    backlog_latest_at = int((unread_row["backlog_latest_at"] if unread_row else 0) or 0)
    total_count = int((unread_row["total_cnt"] if unread_row else 0) or 0)
    last_event_at = int(row["last_event_at"] or 0)
    err_code = str(row["last_error_code"] or "")
    err_at = int(row["last_error_at"] or 0)
    last_error = (
        {
            "code": err_code,
            "at": err_at,
            "text": ERROR_TEXTS.get(err_code, "请求没有成功"),
        }
        if err_code
        else None
    )

    if status == "revoked":
        state = "revoked"
    elif status == "paused":
        state = "paused"
    elif last_event_at > 0:
        # A later rejection is a delivery warning, not a failed first connection.
        state = "connected"
    elif err_code:
        state = "error"
    else:
        state = "waiting"

    backlog_notice = _compute_backlog_notice(conn, sid)

    return {
        "id": sid,
        "name": str(row["name"] or ""),
        "template": tpl_id,
        "template_name": tpl["name"] if tpl else tpl_id,
        "status": status,
        "state": state,
        "unread": unread,
        "backlog_count": backlog_count,
        "backlog_latest_at": backlog_latest_at,
        "backlog_notice": backlog_notice,
        "total_count": total_count,
        "created_at": int(row["created_at"] or 0),
        "updated_at": int(row["updated_at"] or 0),
        "revoked_at": int(row["revoked_at"] or 0),
        "last_event_at": last_event_at,
        "last_error": last_error,
        "rules": _parse_rules_json(tpl_id, str(row["rules_json"] or "{}")),
    }


def list_sources_summary(db_path: Path | None = None) -> list[dict[str, Any]]:
    conn = db.get_conn(db_path)
    try:
        init_tables(conn)
        rows = conn.execute(
            """
            SELECT * FROM app_sources
            ORDER BY
              CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END ASC,
              created_at DESC
            """
        ).fetchall()
        return [_row_to_source_summary(conn, r) for r in rows]
    finally:
        conn.close()


def get_source_summary(source_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    conn = db.get_conn(db_path)
    try:
        init_tables(conn)
        row = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            return None
        return _row_to_source_summary(conn, row)
    finally:
        conn.close()


def _commit_source(conn: sqlite3.Connection, source_id: str) -> dict[str, Any]:
    # Return the snapshot of this write, even if another window revokes/deletes
    # the source immediately afterwards.
    row = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
    summary = _row_to_source_summary(conn, row)
    conn.commit()
    return summary


def create_source(
    name: str,
    template_id: str,
    rules: Any = None,
    *,
    base_url: str = "http://127.0.0.1:18968",
    db_path: Path | None = None,
) -> dict[str, Any]:
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("请填写应用名称")
    if len(clean_name) > 20:
        raise ValueError("应用名称不能超过 20 个字")
    tpl_id = str(template_id or "").strip()
    if tpl_id not in TEMPLATES:
        raise ValueError("请选择正确的应用类型")

    norm_rules = validate_and_normalize_rules(tpl_id, rules)
    now = db.now_ts()
    raw_key = _generate_api_key()
    key_hash = _hash_key(raw_key)

    conn = db.get_conn(db_path)
    try:
        init_tables(conn)
        sid = _generate_source_id(conn)
        conn.execute(
            """
            INSERT INTO app_sources (
                id, name, template, status, key_hash, rules_json,
                created_at, updated_at, revoked_at, last_event_at, last_error_code, last_error_at
            ) VALUES (?, ?, ?, 'active', ?, ?, ?, ?, 0, 0, '', 0)
            """,
            (sid, clean_name, tpl_id, key_hash, json.dumps(norm_rules, ensure_ascii=False), now, now),
        )
        summary = _commit_source(conn, sid)
    finally:
        conn.close()

    agent_text = build_agent_text(
        base_url=base_url,
        source_id=sid,
        source_name=clean_name,
        template_id=tpl_id,
        api_key=raw_key,
    )
    return {"ok": True, "source": summary, "key": raw_key, "agent_text": agent_text}


def update_source(source_id: str, patch: dict[str, Any], db_path: Path | None = None) -> tuple[int, dict[str, Any]]:
    if not isinstance(patch, dict):
        return 400, {"ok": False, "error": "bad_request", "message": "请求格式不对"}
    allowed_patch = {"name", "status", "rules", "backlog_ack"}
    if set(patch.keys()) - allowed_patch:
        return 400, {"ok": False, "error": "bad_request", "message": "包含不允许修改的字段"}
    if "backlog_ack" in patch and not isinstance(patch["backlog_ack"], bool):
        return 400, {"ok": False, "error": "bad_request", "message": "backlog_ack 必须是布尔值"}

    conn = db.get_conn(db_path)
    try:
        _ensure_tables(conn)
        # Serialize the status check and write. A concurrent revoke must be final.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            return 404, {"ok": False, "error": "unknown_source", "message": "未找到这个应用"}
        if row["status"] == "revoked":
            return 400, {"ok": False, "error": "source_revoked", "message": "已撤销的应用不能修改，可以删除记录"}

        updates: dict[str, Any] = {}
        if "name" in patch:
            nm = str(patch["name"] or "").strip()
            if not nm or len(nm) > 20:
                return 400, {"ok": False, "error": "bad_request", "message": "应用名称需在 1 到 20 个字之间"}
            updates["name"] = nm
        if "status" in patch:
            st = str(patch["status"] or "")
            if st not in ("active", "paused"):
                return 400, {"ok": False, "error": "bad_request", "message": "状态只能切换为启用或暂停提醒"}
            updates["status"] = st
        if "rules" in patch:
            cur_rules = _parse_rules_json(str(row["template"]), str(row["rules_json"] or "{}"))
            try:
                norm = validate_and_normalize_rules(str(row["template"]), patch["rules"], base_rules=cur_rules)
            except ValueError as exc:
                return 400, {"ok": False, "error": "bad_request", "message": str(exc)}
            updates["rules_json"] = json.dumps(norm, ensure_ascii=False)

        do_ack = patch.get("backlog_ack") is True
        if not updates and "backlog_ack" not in patch:
            return 400, {"ok": False, "error": "bad_request", "message": "没有可更新的内容"}

        if updates:
            updates["updated_at"] = db.now_ts()
            sets = ", ".join(f"{k} = ?" for k in updates.keys())
            conn.execute(f"UPDATE app_sources SET {sets} WHERE id = ?", list(updates.values()) + [source_id])
        if do_ack:
            max_row = conn.execute(
                "SELECT COALESCE(MAX(rowid), 0) AS max_id FROM app_events WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            max_id = int((max_row["max_id"] if max_row else 0) or 0)
            conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (_backlog_ack_meta_key(source_id), str(max_id)),
            )
        return 200, {"ok": True, "source": _commit_source(conn, source_id)}
    finally:
        conn.close()


def rotate_source_key(
    source_id: str,
    *,
    base_url: str = "http://127.0.0.1:18968",
    db_path: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    conn = db.get_conn(db_path)
    try:
        _ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            return 404, {"ok": False, "error": "unknown_source", "message": "未找到这个应用"}
        if row["status"] == "revoked":
            return 400, {"ok": False, "error": "source_revoked", "message": "已撤销的应用不能重新生成密钥"}

        raw_key = _generate_api_key()
        key_hash = _hash_key(raw_key)
        now = db.now_ts()
        conn.execute(
            """
            UPDATE app_sources
            SET key_hash = ?, updated_at = ?, last_event_at = 0, last_error_code = '', last_error_at = 0
            WHERE id = ?
            """,
            (key_hash, now, source_id),
        )
        summary = _commit_source(conn, source_id)
        agent_text = build_agent_text(
            base_url=base_url,
            source_id=source_id,
            source_name=summary["name"],
            template_id=summary["template"],
            api_key=raw_key,
        )
        return 200, {"ok": True, "key": raw_key, "agent_text": agent_text, "source": summary}
    finally:
        conn.close()


def revoke_source(source_id: str, db_path: Path | None = None) -> tuple[int, dict[str, Any]]:
    conn = db.get_conn(db_path)
    try:
        _ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            return 404, {"ok": False, "error": "unknown_source", "message": "未找到这个应用"}
        if row["status"] == "revoked":
            return 200, {"ok": True, "source": _row_to_source_summary(conn, row)}
        now = db.now_ts()
        conn.execute(
            """
            UPDATE app_sources
            SET status = 'revoked', key_hash = '', revoked_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, now, source_id),
        )
        return 200, {"ok": True, "source": _commit_source(conn, source_id)}
    finally:
        conn.close()


def delete_source(source_id: str, db_path: Path | None = None) -> tuple[int, dict[str, Any]]:
    conn = db.get_conn(db_path)
    try:
        _ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            return 404, {"ok": False, "error": "unknown_source", "message": "未找到这个应用"}
        if row["status"] != "revoked":
            return 400, {"ok": False, "error": "not_revoked", "message": "请先撤销这个应用，再删除记录"}
        conn.execute("DELETE FROM app_events WHERE source_id = ?", (source_id,))
        conn.execute("DELETE FROM meta WHERE key = ?", (_backlog_ack_meta_key(source_id),))
        conn.execute("DELETE FROM app_sources WHERE id = ?", (source_id,))
        conn.commit()
        return 200, {"ok": True, "id": source_id}
    finally:
        conn.close()


def mark_all_read(source_id: str, db_path: Path | None = None) -> tuple[int, dict[str, Any]]:
    conn = db.get_conn(db_path)
    try:
        _ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            return 404, {"ok": False, "error": "unknown_source", "message": "未找到这个应用"}
        if row["status"] == "revoked":
            return 400, {"ok": False, "error": "source_revoked", "message": "已撤销的应用只能查看或删除记录"}
        conn.execute("UPDATE app_events SET is_read = 1 WHERE source_id = ? AND is_read = 0", (source_id,))
        return 200, {"ok": True, "source": _commit_source(conn, source_id)}
    finally:
        conn.close()


def list_records(source_id: str, *, limit: int = 100, db_path: Path | None = None) -> tuple[int, dict[str, Any]]:
    lim = max(1, min(500, int(limit or 100)))
    conn = db.get_conn(db_path)
    try:
        init_tables(conn)
        srow = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not srow:
            return 404, {"ok": False, "error": "unknown_source", "message": "未找到这个应用"}
        tpl_id = str(srow["template"])
        rows = conn.execute(
            """
            SELECT rowid, * FROM app_events
            WHERE source_id = ? AND delivery != 'ignored'
            ORDER BY received_at DESC, rowid DESC
            LIMIT ?
            """,
            (source_id, lim),
        ).fetchall()
        records = []
        for r in rows:
            ev_type = str(r["type"])
            val = float(r["value"]) if r["value"] is not None else None
            delivery = str(r["delivery"])
            records.append(
                {
                    "event_id": str(r["event_id"]),
                    "type": ev_type,
                    "label": event_label(tpl_id, ev_type),
                    "value": val,
                    "value_text": format_value_text(tpl_id, ev_type, val),
                    "event_ts": int(r["event_ts"]),
                    "received_at": int(r["received_at"]),
                    "delivery": delivery,
                    "delivery_text": DELIVERY_TEXTS.get(delivery, delivery),
                    "is_backlog": bool(r["is_backlog"]),
                    "is_read": bool(r["is_read"]),
                    "need_check": ev_type == "unmatched_payment",
                }
            )
        return 200, {
            "ok": True,
            "source": _row_to_source_summary(conn, srow),
            "records": records,
        }
    finally:
        conn.close()


def _safe_err_id(raw_id: Any) -> str:
    if isinstance(raw_id, str):
        return raw_id[:64]
    if isinstance(raw_id, int) and not isinstance(raw_id, bool):
        try:
            if abs(raw_id) < 10**64:
                return str(raw_id)[:64]
        except Exception:
            pass
    return ""


def _validate_single_event(raw: Any, template_id: str, now: int) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    if not isinstance(raw, dict):
        return None, {"id": "", "reason": "bad_id"}

    raw_id = raw.get("id")
    err_id = _safe_err_id(raw_id)

    extra = set(raw.keys()) - ALLOWED_EVENT_FIELDS
    if extra:
        return None, {"id": err_id, "reason": "unknown_field"}

    if not isinstance(raw_id, str) or not EVENT_ID_RE.fullmatch(raw_id):
        return None, {"id": err_id, "reason": "bad_id"}

    ev_type = raw.get("type")
    if not isinstance(ev_type, str) or (ev_type != "test" and _event_spec(template_id, ev_type) is None):
        return None, {"id": raw_id, "reason": "unknown_type"}

    ts = raw.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, int):
        return None, {"id": raw_id, "reason": "bad_ts"}
    if ts < now - TS_PAST_LIMIT_SEC or ts > now + TS_FUTURE_LIMIT_SEC:
        return None, {"id": raw_id, "reason": "bad_ts"}

    val: float | None = None
    if "value" in raw and raw["value"] is not None:
        fv = _parse_finite_number(raw["value"])
        if fv is None:
            return None, {"id": raw_id, "reason": "bad_value"}
        if ev_type in ("task_failed", "test"):
            val = None
        elif template_id == "payments":
            if fv < 0:
                return None, {"id": raw_id, "reason": "bad_value"}
            rv = round(fv, 2)
            val = 0.0 if rv == 0.0 else rv
        elif template_id == "tasks" and ev_type == "task_done":
            if fv < 0:
                return None, {"id": raw_id, "reason": "bad_value"}
            val = 0.0 if fv == 0.0 else fv
        else:
            val = 0.0 if fv == 0.0 else fv

    sender_notified = False
    if "sender_notified" in raw and raw["sender_notified"] is not None:
        if not isinstance(raw["sender_notified"], bool):
            return None, {"id": raw_id, "reason": "bad_value"}
        sender_notified = raw["sender_notified"]

    return (
        {
            "id": raw_id,
            "type": ev_type,
            "ts": ts,
            "value": val,
            "sender_notified": sender_notified,
        },
        None,
    )


def _decide_delivery(
    ev: dict[str, Any],
    *,
    source_status: str,
    template_id: str,
    rules: dict[str, Any],
    desktop_dnd: bool,
) -> tuple[str, int]:
    """Return (delivery, is_read) following SPEC §3 priority 1..7."""
    ev_type = ev["type"]
    if ev_type == "test":
        return "test", 1

    rule = rules.get(ev_type) or {}
    action = str(rule.get("action") or "toast")
    if action == "ignore":
        return "ignored", 1
    if ev["sender_notified"]:
        return "sender", 0
    if source_status == "paused":
        return "paused", 0
    if action == "record":
        return "record", 0

    ev_spec = _event_spec(template_id, ev_type)
    if ev_spec and ev_spec.get("has_min_value"):
        min_val = float(rule.get("min_value") or 0)
        if min_val > 0 and (ev["value"] is None or ev["value"] < min_val):
            return "record", 0

    if desktop_dnd:
        return "muted", 0

    return "toast", 0


def _dispatch_app_toasts(
    *,
    source_id: str,
    source_name: str,
    template_id: str,
    accepted_events: list[dict[str, Any]],
    db_path: Path | None = None,
) -> None:
    tpl = TEMPLATES[template_id]
    default_badge = tpl["badge"]

    test_events = [e for e in accepted_events if e["delivery"] == "test"]
    toast_events = [e for e in accepted_events if e["delivery"] == "toast"]

    if test_events:
        notifiers.push_host_toast_event(
            source_name,
            "试发成功",
            category="app",
            badge_text=default_badge,
            jump_url="",
            app_source_id=source_id,
            force_bypass_dnd=True,
            db_path=db_path,
        )

    if not toast_events:
        return

    if len(toast_events) >= 3:
        need_check = sum(1 for e in toast_events if e["type"] == "unmatched_payment")
        backlog_cnt = sum(1 for e in toast_events if e["is_backlog"])
        total = len(toast_events)
        if backlog_cnt == total:
            prefix = f"补收 {total} 条离线期间的记录"
        elif backlog_cnt > 0:
            prefix = f"收到 {total} 条新记录（含 {backlog_cnt} 条补收）"
        else:
            prefix = f"收到 {total} 条新记录"
        body = f"{prefix}（其中 {need_check} 条需要核对）" if need_check > 0 else prefix
        badge = "需要核对" if need_check > 0 else default_badge
        notifiers.push_host_toast_event(
            source_name,
            body,
            category="app",
            badge_text=badge,
            jump_url="",
            app_source_id=source_id,
            db_path=db_path,
        )
        return

    for ev in toast_events:
        ev_spec = _event_spec(template_id, ev["type"])
        badge = (ev_spec.get("badge") if ev_spec else None) or default_badge
        body = format_event_body(template_id, ev["type"], ev["value"])
        notifiers.push_host_toast_event(
            source_name,
            body,
            category="app",
            badge_text=badge,
            jump_url="",
            app_source_id=source_id,
            db_path=db_path,
        )


def ingest_events(
    source_id: str,
    events_payload: Any,
    *,
    bearer_key: str | None = None,
    prechecked_key_hash: str | None = None,
    skip_auth: bool = False,
    mark_connected: bool = True,
    db_path: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Validate, persist & commit, then dispatch desktop toasts for an event batch."""
    accepted_ids: list[str] = []
    duplicate_ids: list[str] = []
    rejected: list[dict[str, str]] = []
    accepted_records: list[dict[str, Any]] = []

    conn = db.get_conn(db_path)
    try:
        _ensure_tables(conn)
        conn.execute("BEGIN IMMEDIATE")
        now = db.now_ts()
        srow = conn.execute("SELECT * FROM app_sources WHERE id = ?", (source_id,)).fetchone()
        if not srow:
            conn.rollback()
            return 404, {"ok": False, "error": "unknown_source", "message": "来源不存在"}
        if srow["status"] == "revoked":
            conn.rollback()
            return 403, {"ok": False, "error": "source_revoked", "message": "这个应用已撤销，请停止发送"}
        if not skip_auth:
            stored_hash = str(srow["key_hash"] or "")
            candidate = str(bearer_key or "")
            if not stored_hash or not candidate or not hmac.compare_digest(stored_hash, _hash_key(candidate)):
                # A valid key may have been rotated while HTTP was reading the
                # request. Don't attribute an old request to the new key.
                if prechecked_key_hash is None or prechecked_key_hash == stored_hash:
                    conn.execute(
                        "UPDATE app_sources SET last_error_code = 'bad_key', last_error_at = ? WHERE id = ?",
                        (now, source_id),
                    )
                    conn.commit()
                return 401, {"ok": False, "error": "bad_key", "message": "来源密钥不对"}

        if not isinstance(events_payload, dict) or set(events_payload.keys()) != {"events"}:
            conn.execute(
                "UPDATE app_sources SET last_error_code = 'bad_request', last_error_at = ? WHERE id = ?",
                (now, source_id),
            )
            conn.commit()
            return 400, {"ok": False, "error": "bad_request", "message": "请求体必须是仅含 events 字段的 JSON 对象"}

        raw_events = events_payload.get("events")
        if not isinstance(raw_events, list) or len(raw_events) > MAX_BATCH_EVENTS:
            conn.execute(
                "UPDATE app_sources SET last_error_code = 'bad_request', last_error_at = ? WHERE id = ?",
                (now, source_id),
            )
            conn.commit()
            return 400, {"ok": False, "error": "bad_request", "message": f"events 必须是数组且每次不超过 {MAX_BATCH_EVENTS} 条"}

        desktop_dnd = False
        try:
            dnd_row = conn.execute("SELECT value_json FROM settings WHERE key = 'desktop_dnd'").fetchone()
            if dnd_row:
                desktop_dnd = bool(json.loads(dnd_row["value_json"]))
        except Exception:
            desktop_dnd = False

        source_name = str(srow["name"])
        template_id = str(srow["template"])
        source_status = str(srow["status"])
        rules = _parse_rules_json(template_id, str(srow["rules_json"] or "{}"))

        for item in raw_events:
            ev, err = _validate_single_event(item, template_id, now)
            if err is not None:
                rejected.append(err)
                continue

            assert ev is not None
            delivery, is_read = _decide_delivery(
                ev,
                source_status=source_status,
                template_id=template_id,
                rules=rules,
                desktop_dnd=desktop_dnd,
            )
            is_backlog = 0 if ev["type"] == "test" else (1 if (now - ev["ts"]) > BACKLOG_THRESHOLD_SEC else 0)
            # Keep the deduplication row for ignored events, never the amount or duration.
            stored_value = None if delivery == "ignored" else ev["value"]

            cur = conn.execute(
                """
                INSERT OR IGNORE INTO app_events (
                    source_id, event_id, type, value, event_ts, received_at, delivery, is_backlog, is_read
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (source_id, ev["id"], ev["type"], stored_value, ev["ts"], now, delivery, is_backlog, is_read),
            )
            if cur.rowcount > 0:
                accepted_ids.append(ev["id"])
                if delivery == "ignored":
                    continue
                accepted_records.append(
                    {
                        "id": ev["id"],
                        "type": ev["type"],
                        "value": ev["value"],
                        "ts": ev["ts"],
                        "delivery": delivery,
                        "is_backlog": bool(is_backlog),
                    }
                )
            else:
                duplicate_ids.append(ev["id"])

        if rejected:
            conn.execute(
                "UPDATE app_sources SET last_error_code = ?, last_error_at = ? WHERE id = ?",
                (rejected[-1]["reason"], now, source_id),
            )
            if mark_connected and accepted_ids:
                conn.execute("UPDATE app_sources SET last_event_at = ? WHERE id = ?", (now, source_id))
        elif mark_connected and accepted_ids:
            conn.execute(
                "UPDATE app_sources SET last_event_at = ?, last_error_code = '', last_error_at = 0 WHERE id = ?",
                (now, source_id),
            )

        # Persist and commit BEFORE dispatching toasts or acknowledging HTTP 200
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if accepted_records:
        _dispatch_app_toasts(
            source_id=source_id,
            source_name=source_name,
            template_id=template_id,
            accepted_events=accepted_records,
            db_path=db_path,
        )

    return 200, {
        "ok": True,
        "accepted": accepted_ids,
        "duplicate": duplicate_ids,
        "rejected": rejected,
    }


def send_local_test(source_id: str, db_path: Path | None = None) -> tuple[int, dict[str, Any]]:
    """Run a local test event through the exact same ingestion pipeline."""
    ev_id = "localtest_" + secrets.token_hex(8)
    status, res = ingest_events(
        source_id,
        {"events": [{"id": ev_id, "type": "test", "ts": db.now_ts()}]},
        skip_auth=True,
        mark_connected=False,
        db_path=db_path,
    )
    if status != 200:
        return status, res
    return 200, {
        "ok": True,
        "event_id": ev_id,
        "source": get_source_summary(source_id, db_path=db_path),
    }


def _extract_bearer(handler: Any) -> str:
    auth_hdr = str(handler.headers.get("Authorization") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return ""


def _get_all_headers(headers: Any, name: str) -> list[str]:
    if hasattr(headers, "get_all"):
        return list(headers.get_all(name) or [])
    val = headers.get(name)
    return [str(val)] if val is not None else []


def _base_url_from_handler(handler: Any) -> str:
    # A copied sender guide contains the source key. Never turn an arbitrary
    # Host header (e.g. a forwarded Web request) into a destination for it.
    host = str(handler.headers.get("Host") or "").strip(" \t")
    match = _LOCAL_HOST.fullmatch(host)
    if match and 1 <= int(match[1] or 80) <= 65535:
        return f"http://{host}"
    return f"http://127.0.0.1:{handler.server.server_port}"


def _read_bounded_json(handler: Any, max_bytes: int) -> tuple[Any, str | None]:
    if _get_all_headers(handler.headers, "Transfer-Encoding"):
        handler.close_connection = True
        return None, "bad_request"
    cl_values = _get_all_headers(handler.headers, "Content-Length")
    if len(cl_values) > 1:
        handler.close_connection = True
        return None, "bad_request"
    if not cl_values:
        clen = 0
    else:
        raw_clen = str(cl_values[0]).strip()
        if not _CONTENT_LENGTH_RE.match(raw_clen):
            handler.close_connection = True
            return None, "bad_request"
        clen = int(raw_clen)
    if clen < 0 or clen > max_bytes:
        handler.close_connection = True
        return None, "bad_request"
    if clen == 0:
        return {}, None
    raw = handler.rfile.read(clen)
    if len(raw) != clen or len(raw) > max_bytes:
        handler.close_connection = True
        return None, "bad_request"
    try:
        return json.loads(raw.decode("utf-8")), None
    except Exception:
        return None, "bad_request"


def can_read_apps(handler: Any, *, allow_host: bool = False) -> bool:
    """One gate for app management, embedded summaries and card data.

    Fetch Metadata protects the standalone page against other browser origins,
    but only the desktop host has an independent, per-launch credential.
    """
    session = getattr(handler.server, "app_session", None)
    sites = _get_all_headers(handler.headers, "Sec-Fetch-Site")
    page = len(sites) == 1 and sites[0].strip().lower() == "same-origin"
    if session is None:
        return page
    if not session or not session.isascii() or not (page or (allow_host and not sites)):
        return False
    supplied = _get_all_headers(handler.headers, "X-Perch-App-Session")
    return (len(supplied) == 1 and supplied[0].isascii()
            and hmac.compare_digest(session, supplied[0]))


def handle_http(handler: Any, method: str, path: str, qs: dict[str, list[str]]) -> None:
    """Route all /api/apps and /api/apps/* requests."""
    sub = path[len("/api/apps"):].strip("/")
    parts = [p for p in sub.split("/") if p]
    sec_fetch_site = str(handler.headers.get("Sec-Fetch-Site") or "").strip().lower()
    is_events_endpoint = method == "POST" and len(parts) == 2 and parts[1] == "events"

    if is_events_endpoint:
        if len(_get_all_headers(handler.headers, "Sec-Fetch-Site")) > 1 or sec_fetch_site not in ("", "none"):
            handler.close_connection = True
            handler._send_json(
                {"ok": False, "error": "page_only", "message": "浏览器页面不能直接发送事件"},
                status=403,
            )
            return
    else:
        if not can_read_apps(handler):
            handler.close_connection = True
            handler._send_json(
                {"ok": False, "error": "page_only", "message": "请在 Perch 窗口里操作"},
                status=403,
            )
            return

    # GET /api/apps
    if method == "GET" and not parts:
        handler._send_json({"ok": True, "templates": list_templates(), "sources": list_sources_summary()})
        return

    # POST /api/apps
    if method == "POST" and not parts:
        body, err = _read_bounded_json(handler, MAX_BODY_BYTES)
        if err or not isinstance(body, dict):
            handler._send_json({"ok": False, "error": "bad_request", "message": "请求格式不对"}, status=400)
            return
        try:
            res = create_source(
                name=body.get("name", ""),
                template_id=body.get("template", ""),
                rules=body.get("rules"),
                base_url=_base_url_from_handler(handler),
            )
            handler._send_json(res, status=200)
        except ValueError as exc:
            handler._send_json({"ok": False, "error": "bad_request", "message": str(exc)}, status=400)
        return

    if not parts:
        handler.close_connection = True
        handler._send_json({"ok": False, "error": f"未知接口：{path}"}, status=404)
        return

    source_id = parts[0]

    # POST /api/apps/<id>/events
    if method == "POST" and len(parts) == 2 and parts[1] == "events":
        # Lightweight 404/403/401 fast reject before reading up to 32 KB body;
        # ingest_events re-verifies key_hash atomically inside BEGIN IMMEDIATE.
        conn = db.get_conn()
        try:
            _ensure_tables(conn)
            srow = conn.execute("SELECT status, key_hash FROM app_sources WHERE id = ?", (source_id,)).fetchone()
            if not srow:
                handler.close_connection = True
                handler._send_json({"ok": False, "error": "unknown_source", "message": "来源不存在"}, status=404)
                return
            if srow["status"] == "revoked":
                handler.close_connection = True
                handler._send_json({"ok": False, "error": "source_revoked", "message": "这个应用已撤销，请停止发送"}, status=403)
                return
            token = _extract_bearer(handler)
            stored_hash = str(srow["key_hash"] or "")
            if not stored_hash or not token or not hmac.compare_digest(stored_hash, _hash_key(token)):
                conn.execute(
                    """UPDATE app_sources SET last_error_code = 'bad_key', last_error_at = ?
                       WHERE id = ? AND key_hash = ? AND status != 'revoked'""",
                    (db.now_ts(), source_id, stored_hash),
                )
                conn.commit()
                handler.close_connection = True
                handler._send_json({"ok": False, "error": "bad_key", "message": "来源密钥不对"}, status=401)
                return
        finally:
            conn.close()

        payload, err = _read_bounded_json(handler, MAX_BODY_BYTES)
        # Invalid frames (payload=None) must pass the same transactional key
        # recheck before recording bad_request, just like a valid JSON body.
        status, res = ingest_events(source_id, payload, bearer_key=token, prechecked_key_hash=stored_hash)
        if err and status == 400:
            res["message"] = "请求格式错误或超过 32 KB 限制"
        handler._send_json(res, status=status)
        return

    # GET /api/apps/<id>/records
    if method == "GET" and len(parts) == 2 and parts[1] == "records":
        try:
            limit = int((qs.get("limit") or ["100"])[0] or 100)
        except ValueError:
            limit = 100
        status, res = list_records(source_id, limit=limit)
        handler._send_json(res, status=status)
        return

    # PATCH /api/apps/<id>
    if method == "PATCH" and len(parts) == 1:
        body, err = _read_bounded_json(handler, MAX_BODY_BYTES)
        if err or not isinstance(body, dict):
            handler._send_json({"ok": False, "error": "bad_request", "message": "请求格式不对"}, status=400)
            return
        status, res = update_source(source_id, body)
        handler._send_json(res, status=status)
        return

    # Even actions without arguments must reject malformed frames before writing.
    action = None
    if method == "DELETE" and len(parts) == 1:
        action = delete_source
    elif method == "POST" and len(parts) == 2:
        action = {
            "test": send_local_test,
            "rotate-key": lambda sid: rotate_source_key(sid, base_url=_base_url_from_handler(handler)),
            "revoke": revoke_source,
            "read-all": mark_all_read,
        }.get(parts[1])
    if action is not None:
        body, err = _read_bounded_json(handler, MAX_BODY_BYTES)
        if err or body != {}:
            handler._send_json({"ok": False, "error": "bad_request", "message": "此操作不接受额外参数"}, status=400)
            return
        status, res = action(source_id)
        handler._send_json(res, status=status)
        return

    handler.close_connection = True
    handler._send_json({"ok": False, "error": f"未知接口：{path}"}, status=404)
