"""SQLite WAL persistence layer (Schema v2) + lossless legacy radar.db migrator."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import time

from perch import clues, paths

SCHEMA_VERSION = 3

DEFAULT_SETTINGS = {
    "poll_interval_min": 20,
    "pm_poll_interval_min": 2,
    "active_hour_start": 8,
    "active_hour_end": 23,
    "scheduler_paused": False,
    "smart_backoff": True,
    "notify_up_dynamics": True,
    "notify_community_links": True,
    "fav_auto_pause_removed": False,
    "default_preset": clues.DEFAULT_PRESET_ID,
    "custom_keywords": ", ".join(clues.DEFAULT_KEYWORDS),
    "network_mode": "system",  # system | direct_cn | custom_proxy
    "custom_proxy": "",
    "theme": "light",
    "close_to_tray": True,
    "auto_start": False,
    "desktop_sound": True,
    "desktop_card_duration_sec": 8,
    "desktop_dnd": False,
    "prompt_template": (
        "请帮我梳理这条 B 站蹲到的更新内容与附带链接：\n\n"
        "- 标题：《{title}》（UP：{author}）\n"
        "- 链接：{url}\n"
        "{note_line}"
        "{resources_block}"
        "{quotes_block}"
    ),
    "fav_lookup_uid": "",
    "fav_lookup_name": "",
    "fav_lookup_ids": None,  # Last successful snapshot, including an empty result
    "fav_lookup_fid": "",
    "pm_external_notifications": False,
    "pm_external_after_id": 0,
}


def now_ts() -> int:
    return int(time.time())


def get_conn(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or paths.get_db_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: Path | None = None) -> None:
    conn = get_conn(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS targets (
                target_key TEXT PRIMARY KEY,
                target_type TEXT NOT NULL DEFAULT 'video',
                bvid TEXT NOT NULL DEFAULT '',
                oid TEXT NOT NULL DEFAULT '',
                comment_type INTEGER NOT NULL DEFAULT 1,
                title TEXT NOT NULL DEFAULT '',
                author TEXT NOT NULL DEFAULT '',
                author_mid INTEGER NOT NULL DEFAULT 0,
                cover_url TEXT NOT NULL DEFAULT '',
                jump_url TEXT NOT NULL DEFAULT '',
                pubdate INTEGER NOT NULL DEFAULT 0,
                description TEXT NOT NULL DEFAULT '',
                stat_json TEXT NOT NULL DEFAULT '{}',
                pinned_json TEXT NOT NULL DEFAULT '[]',
                pages_json TEXT NOT NULL DEFAULT '[]',
                season_json TEXT NOT NULL DEFAULT '{}',
                watch_note TEXT NOT NULL DEFAULT '',
                preset_id TEXT NOT NULL DEFAULT '',
                custom_keywords TEXT NOT NULL DEFAULT '',
                up_only INTEGER NOT NULL DEFAULT 0,
                deep_scan INTEGER NOT NULL DEFAULT 0,
                source_type TEXT NOT NULL DEFAULT 'manual',
                source_fav_id TEXT NOT NULL DEFAULT '',
                source_fav_name TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'watching',
                monitor_up_dynamics INTEGER NOT NULL DEFAULT 1,
                baseline_done INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                last_checked_at INTEGER NOT NULL DEFAULT 0,
                next_check_at INTEGER NOT NULL DEFAULT 0,
                last_signal_at INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_key TEXT NOT NULL,
                fingerprint TEXT NOT NULL UNIQUE,
                channel TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'high',
                is_baseline INTEGER NOT NULL DEFAULT 0,
                is_read INTEGER NOT NULL DEFAULT 0,
                notify_status TEXT NOT NULL DEFAULT 'skip',
                author_name TEXT NOT NULL DEFAULT '',
                author_mid INTEGER NOT NULL DEFAULT 0,
                is_up INTEGER NOT NULL DEFAULT 0,
                title TEXT NOT NULL DEFAULT '',
                content TEXT NOT NULL DEFAULT '',
                parent_author TEXT NOT NULL DEFAULT '',
                parent_content TEXT NOT NULL DEFAULT '',
                diff_before TEXT NOT NULL DEFAULT '',
                diff_after TEXT NOT NULL DEFAULT '',
                clues_json TEXT NOT NULL DEFAULT '{}',
                images_json TEXT NOT NULL DEFAULT '[]',
                jump_url TEXT NOT NULL DEFAULT '',
                source_ts INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL DEFAULT 0,
                notified_at INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (target_key) REFERENCES targets(target_key) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_signals_target_time
                ON signals(target_key, source_ts DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_signals_notify
                ON signals(notify_status, is_baseline, priority);

            CREATE TABLE IF NOT EXISTS reply_cursors (
                target_key TEXT NOT NULL,
                root_rpid INTEGER NOT NULL,
                last_rcount INTEGER NOT NULL DEFAULT 0,
                up_replied INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (target_key, root_rpid),
                FOREIGN KEY (target_key) REFERENCES targets(target_key) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS fav_folders (
                media_id TEXT PRIMARY KEY,
                owner_uid INTEGER NOT NULL DEFAULT 0,
                owner_name TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                media_count INTEGER NOT NULL DEFAULT 0,
                is_public INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 0,
                last_synced_at INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS notify_channels (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 0,
                config_json TEXT NOT NULL DEFAULT '{}',
                last_ok_at INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS notify_deliveries (
                signal_id INTEGER NOT NULL,
                channel_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'sent',
                sent_at INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (signal_id, channel_id),
                FOREIGN KEY (signal_id) REFERENCES signals(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS notify_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at INTEGER NOT NULL,
                channel_id TEXT NOT NULL DEFAULT '',
                channel_name TEXT NOT NULL DEFAULT '',
                ok INTEGER NOT NULL,
                signal_count INTEGER NOT NULL DEFAULT 0,
                summary TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS poll_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at INTEGER NOT NULL,
                finished_at INTEGER NOT NULL DEFAULT 0,
                trigger TEXT NOT NULL DEFAULT 'manual',
                checked_count INTEGER NOT NULL DEFAULT 0,
                new_signals INTEGER NOT NULL DEFAULT 0,
                notified_count INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS pm_rules (
                id TEXT PRIMARY KEY,
                mode TEXT NOT NULL DEFAULT 'rule',
                name TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                muted INTEGER NOT NULL DEFAULT 0,
                target_uids_json TEXT NOT NULL DEFAULT '[]',
                target_meta_json TEXT NOT NULL DEFAULT '{}',
                relation_scope TEXT NOT NULL DEFAULT 'all',
                min_followers INTEGER NOT NULL DEFAULT 0,
                max_followers INTEGER NOT NULL DEFAULT 0,
                min_level INTEGER NOT NULL DEFAULT 0,
                max_level INTEGER NOT NULL DEFAULT 6,
                official_only INTEGER NOT NULL DEFAULT 0,
                keywords TEXT NOT NULL DEFAULT '',
                exclude_keywords TEXT NOT NULL DEFAULT '',
                require_links INTEGER NOT NULL DEFAULT 0,
                only_after_my_msg INTEGER NOT NULL DEFAULT 0,
                time_window_start TEXT NOT NULL DEFAULT '',
                time_window_end TEXT NOT NULL DEFAULT '',
                date_from INTEGER NOT NULL DEFAULT 0,
                date_to INTEGER NOT NULL DEFAULT 0,
                preset_id TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                baseline_done INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL DEFAULT 0,
                last_checked_at INTEGER NOT NULL DEFAULT 0,
                last_match_at INTEGER NOT NULL DEFAULT 0,
                last_error TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS pm_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id TEXT NOT NULL,
                fingerprint TEXT NOT NULL UNIQUE,
                talker_id INTEGER NOT NULL,
                sender_uid INTEGER NOT NULL,
                sender_name TEXT NOT NULL DEFAULT '',
                sender_face TEXT NOT NULL DEFAULT '',
                sender_followers INTEGER NOT NULL DEFAULT -1,
                sender_level INTEGER NOT NULL DEFAULT 0,
                sender_official TEXT NOT NULL DEFAULT '',
                relation_label TEXT NOT NULL DEFAULT '',
                session_type INTEGER NOT NULL DEFAULT 1,
                msg_key TEXT NOT NULL DEFAULT '',
                msg_seqno INTEGER NOT NULL DEFAULT 0,
                msg_type INTEGER NOT NULL DEFAULT 1,
                content TEXT NOT NULL DEFAULT '',
                images_json TEXT NOT NULL DEFAULT '[]',
                clues_json TEXT NOT NULL DEFAULT '{}',
                matched_reasons_json TEXT NOT NULL DEFAULT '[]',
                is_baseline INTEGER NOT NULL DEFAULT 0,
                is_read INTEGER NOT NULL DEFAULT 0,
                notify_status TEXT NOT NULL DEFAULT 'pending',
                jump_url TEXT NOT NULL DEFAULT '',
                source_ts INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL DEFAULT 0,
                notified_at INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (rule_id) REFERENCES pm_rules(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_pm_messages_rule_time
                ON pm_messages(rule_id, source_ts DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_pm_messages_notify
                ON pm_messages(notify_status, is_baseline);

            CREATE TABLE IF NOT EXISTS pm_session_cursors (
                talker_id INTEGER NOT NULL,
                session_type INTEGER NOT NULL DEFAULT 1,
                last_seqno INTEGER NOT NULL DEFAULT 0,
                last_my_msg_ts INTEGER NOT NULL DEFAULT 0,
                last_checked_at INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (talker_id, session_type)
            );

            CREATE TABLE IF NOT EXISTS pm_user_cache (
                uid INTEGER PRIMARY KEY,
                name TEXT NOT NULL DEFAULT '',
                face TEXT NOT NULL DEFAULT '',
                followers INTEGER NOT NULL DEFAULT -1,
                level INTEGER NOT NULL DEFAULT 0,
                official_type INTEGER NOT NULL DEFAULT -1,
                official_title TEXT NOT NULL DEFAULT '',
                relation_attr INTEGER NOT NULL DEFAULT -1,
                be_relation_attr INTEGER NOT NULL DEFAULT -1,
                updated_at INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS pm_notify_deliveries (
                pm_msg_id INTEGER NOT NULL,
                channel_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'sent',
                sent_at INTEGER NOT NULL DEFAULT 0,
                error TEXT NOT NULL DEFAULT '',
                PRIMARY KEY (pm_msg_id, channel_id),
                FOREIGN KEY (pm_msg_id) REFERENCES pm_messages(id) ON DELETE CASCADE
            );
            """
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value_json) VALUES (?, ?)",
                (k, json.dumps(v, ensure_ascii=False)),
            )
        # Seed default desktop toast channel enabled out-of-the-box (zero setup!)
        conn.execute(
            """
            INSERT OR IGNORE INTO notify_channels(id, kind, name, enabled, config_json)
            VALUES ('desktop_toast', 'desktop_toast', '电脑桌面弹窗', 1, '{}')
            """
        )
        from perch import app_sources
        app_sources.init_tables(conn)
        conn.commit()
    finally:
        conn.close()


def get_settings(db_path: Path | None = None) -> dict:
    conn = get_conn(db_path)
    try:
        rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
        out = dict(DEFAULT_SETTINGS)
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value_json"])
            except Exception:
                pass
        return out
    finally:
        conn.close()


def update_settings(patch: dict, db_path: Path | None = None) -> dict:
    conn = get_conn(db_path)
    try:
        for k, v in patch.items():
            if k not in DEFAULT_SETTINGS or k == "pm_external_after_id":
                continue
            if k == "pm_external_notifications":
                if type(v) is not bool:
                    raise ValueError("请确认是否允许发送私信内容")
                # Existing private matches never become eligible on opt-in.
                if v:
                    conn.execute("""UPDATE settings SET value_json=(
                        SELECT CAST(COALESCE(MAX(id),0) AS TEXT) FROM pm_messages)
                        WHERE key='pm_external_after_id' AND EXISTS (
                        SELECT 1 FROM settings WHERE key='pm_external_notifications' AND value_json!='true')""")
            conn.execute(
                "INSERT INTO settings(key, value_json) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json",
                (k, json.dumps(v, ensure_ascii=False)),
            )
        conn.commit()
    finally:
        conn.close()
    return get_settings(db_path)


def parse_keywords_for_target(target: dict, settings: dict) -> list[str]:
    raw_custom = str(target.get("custom_keywords") or "").strip()
    if raw_custom:
        parts = [p.strip() for p in raw_custom.replace("，", ",").replace("\n", ",").split(",")]
        return [p for p in parts if p]
    preset_id = str(target.get("preset_id") or "").strip()
    if preset_id and preset_id in clues.PRESETS:
        return clues.get_preset_keywords(preset_id)
    global_raw = str(settings.get("custom_keywords") or "").strip()
    if global_raw:
        parts = [p.strip() for p in global_raw.replace("，", ",").replace("\n", ",").split(",")]
        return [p for p in parts if p]
    return clues.get_preset_keywords(str(settings.get("default_preset") or clues.DEFAULT_PRESET_ID))


def row_to_target(r: sqlite3.Row) -> dict:
    d = dict(r)
    for jf, fb in (("stat_json", {}), ("pinned_json", []), ("pages_json", []), ("season_json", {})):
        try:
            d[jf.replace("_json", "")] = json.loads(d.pop(jf) or json.dumps(fb))
        except Exception:
            d[jf.replace("_json", "")] = fb
    d["monitor_up_dynamics"] = bool(d.get("monitor_up_dynamics", 1))
    d["baseline_done"] = bool(d.get("baseline_done", 0))
    d["up_only"] = bool(d.get("up_only", 0))
    d["deep_scan"] = bool(d.get("deep_scan", 0))
    return d


def row_to_signal(r: sqlite3.Row) -> dict:
    d = dict(r)
    try:
        d["clues"] = json.loads(d.pop("clues_json") or "{}")
    except Exception:
        d["clues"] = {}
    try:
        d["images"] = json.loads(d.pop("images_json") or "[]")
    except Exception:
        d["images"] = []
    d["is_baseline"] = bool(d.get("is_baseline", 0))
    d["is_read"] = bool(d.get("is_read", 0))
    d["is_up"] = bool(d.get("is_up", 0))
    return d


def list_targets_with_counts(db_path: Path | None = None) -> list[dict]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT t.*,
              (SELECT COUNT(*) FROM signals s WHERE s.target_key = t.target_key AND s.is_baseline = 0 AND s.is_read = 0) AS unread_count,
              (SELECT COUNT(*) FROM signals s WHERE s.target_key = t.target_key AND s.is_baseline = 0) AS new_total_count,
              (SELECT COUNT(*) FROM signals s WHERE s.target_key = t.target_key) AS total_signal_count,
              (SELECT COUNT(*) FROM signals s WHERE s.target_key = t.target_key AND s.is_up = 1) AS up_signal_count
            FROM targets t
            ORDER BY
              CASE t.status WHEN 'watching' THEN 0 WHEN 'found' THEN 1 ELSE 2 END ASC,
              unread_count DESC,
              t.last_signal_at DESC,
              t.created_at DESC
            """
        ).fetchall()
        return [row_to_target(r) for r in rows]
    finally:
        conn.close()


def get_target_detail(target_key: str, db_path: Path | None = None) -> dict | None:
    conn = get_conn(db_path)
    try:
        trow = conn.execute("SELECT * FROM targets WHERE target_key = ?", (target_key,)).fetchone()
        if not trow:
            return None
        t = row_to_target(trow)
        srows = conn.execute(
            """
            SELECT * FROM signals
            WHERE target_key = ?
            ORDER BY is_baseline ASC, source_ts DESC, id DESC
            LIMIT 250
            """,
            (target_key,),
        ).fetchall()
        signals = [row_to_signal(r) for r in srows]
        t["signals"] = signals
        t["unread_count"] = sum(1 for s in signals if (not s["is_baseline"] and not s["is_read"]))
        t["new_total_count"] = sum(1 for s in signals if not s["is_baseline"])
        return t
    finally:
        conn.close()


def insert_signal_if_new(conn: sqlite3.Connection, rec: dict) -> int:
    """Insert signal if fingerprint is unique. Returns inserted row id (>0) or 0 if duplicate."""
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO signals (
            target_key, fingerprint, channel, priority, is_baseline, is_read, notify_status,
            author_name, author_mid, is_up, title, content, parent_author, parent_content,
            diff_before, diff_after, clues_json, images_json, jump_url, source_ts, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rec["target_key"],
            rec["fingerprint"],
            rec["channel"],
            rec.get("priority", "high"),
            1 if rec.get("is_baseline") else 0,
            1 if rec.get("is_baseline") else 0,
            rec.get("notify_status", "baseline" if rec.get("is_baseline") else "pending"),
            rec.get("author_name", ""),
            int(rec.get("author_mid") or 0),
            1 if rec.get("is_up") else 0,
            rec.get("title", ""),
            rec.get("content", ""),
            rec.get("parent_author", ""),
            rec.get("parent_content", ""),
            rec.get("diff_before", ""),
            rec.get("diff_after", ""),
            json.dumps(rec.get("clues") or {}, ensure_ascii=False),
            json.dumps(rec.get("images") or [], ensure_ascii=False),
            rec.get("jump_url", ""),
            int(rec.get("source_ts") or now_ts()),
            now_ts(),
        ),
    )
    return int(cur.lastrowid or 0) if cur.rowcount > 0 else 0


# ===== Notification Channels CRUD =====

def list_notify_channels(db_path: Path | None = None) -> list[dict]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute("SELECT * FROM notify_channels ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["config"] = json.loads(d.pop("config_json") or "{}")
            except Exception:
                d["config"] = {}
            d["enabled"] = bool(d.get("enabled", 0))
            out.append(d)
        return out
    finally:
        conn.close()


def upsert_notify_channel(
    channel_id: str,
    kind: str,
    name: str,
    enabled: bool,
    config: dict,
    db_path: Path | None = None,
) -> dict:
    conn = get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO notify_channels(id, kind, name, enabled, config_json)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                kind = excluded.kind,
                name = excluded.name,
                enabled = excluded.enabled,
                config_json = excluded.config_json
            """,
            (channel_id, kind, name, 1 if enabled else 0, json.dumps(config or {}, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()
    for ch in list_notify_channels(db_path):
        if ch["id"] == channel_id:
            return ch
    raise RuntimeError("保存通知渠道失败")


def delete_notify_channel(channel_id: str, db_path: Path | None = None) -> bool:
    if channel_id == "desktop_toast":
        raise ValueError("内置桌面弹窗渠道不能删除，可以关闭开关")
    conn = get_conn(db_path)
    try:
        cur = conn.execute("DELETE FROM notify_channels WHERE id = ?", (channel_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# ===== Lossless Legacy radar.db (v1 -> v2) Migration =====

def import_legacy_radar_db(legacy_db_path: Path, db_path: Path | None = None) -> dict:
    """Read-only lossless migration from legacy B站蹲更雷达 v1 radar.db into Perch v2 DB."""
    src_path = Path(legacy_db_path)
    if not src_path.exists():
        raise FileNotFoundError(f"找不到旧版数据库：{src_path}")

    init_db(db_path)
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    dst = get_conn(db_path)
    imported_videos = 0
    imported_signals = 0
    imported_cursors = 0
    imported_favs = 0

    try:
        tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "videos" not in tables:
            raise ValueError("所选文件不是旧版 B站蹲更雷达 数据库（缺少 videos 表）")

        for v in src.execute("SELECT * FROM videos").fetchall():
            bvid = str(v["bvid"])
            cur = dst.execute(
                """
                INSERT OR IGNORE INTO targets (
                    target_key, target_type, bvid, oid, comment_type, title, author, author_mid,
                    cover_url, jump_url, pubdate, description, stat_json, pinned_json,
                    watch_note, source_type, source_fav_id, source_fav_name, status,
                    monitor_up_dynamics, baseline_done, created_at, updated_at,
                    last_checked_at, last_signal_at, last_error
                ) VALUES (?, 'video', ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bvid,
                    bvid,
                    str(v["aid"] or 0),
                    v["title"],
                    v["author"],
                    int(v["author_mid"] or 0),
                    v["cover_url"],
                    f"https://www.bilibili.com/video/{bvid}",
                    int(v["pubdate"] or 0),
                    v["description"],
                    v["stat_json"],
                    v["pinned_json"],
                    v["watch_note"],
                    v["source_type"],
                    v["source_fav_id"],
                    v["source_fav_name"],
                    v["status"],
                    int(v["monitor_up_dynamics"] or 1),
                    int(v["baseline_done"] or 0),
                    int(v["created_at"] or 0),
                    int(v["updated_at"] or 0),
                    int(v["last_checked_at"] or 0),
                    int(v["last_signal_at"] or 0),
                    v["last_error"],
                ),
            )
            if cur.rowcount > 0:
                imported_videos += 1

        if "signals" in tables:
            for s in src.execute("SELECT * FROM signals").fetchall():
                # Old sent/baseline signals stay settled so migrating never re-spams notifications!
                st = str(s["notify_status"] or "skip")
                if st == "pending":
                    st = "skip"
                cur = dst.execute(
                    """
                    INSERT OR IGNORE INTO signals (
                        target_key, fingerprint, channel, priority, is_baseline, is_read, notify_status,
                        author_name, author_mid, is_up, title, content, parent_author, parent_content,
                        diff_before, diff_after, clues_json, images_json, jump_url, source_ts,
                        created_at, notified_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?)
                    """,
                    (
                        s["bvid"],
                        s["fingerprint"],
                        s["channel"],
                        s["priority"],
                        int(s["is_baseline"] or 0),
                        int(s["is_read"] or 0),
                        st,
                        s["author_name"],
                        int(s["author_mid"] or 0),
                        int(s["is_up"] or 0),
                        s["title"],
                        s["content"],
                        s["parent_author"],
                        s["parent_content"],
                        s["diff_before"],
                        s["diff_after"],
                        s["clues_json"],
                        s["jump_url"],
                        int(s["source_ts"] or 0),
                        int(s["created_at"] or 0),
                        int(s["notified_at"] or 0),
                    ),
                )
                if cur.rowcount > 0:
                    imported_signals += 1

        if "reply_cursors" in tables:
            for rc in src.execute("SELECT * FROM reply_cursors").fetchall():
                cur = dst.execute(
                    """
                    INSERT OR IGNORE INTO reply_cursors(target_key, root_rpid, last_rcount, up_replied, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (rc["bvid"], int(rc["root_rpid"]), int(rc["last_rcount"]), int(rc["up_replied"]), int(rc["updated_at"])),
                )
                if cur.rowcount > 0:
                    imported_cursors += 1

        if "fav_folders" in tables:
            for ff in src.execute("SELECT * FROM fav_folders").fetchall():
                cur = dst.execute(
                    """
                    INSERT OR IGNORE INTO fav_folders(media_id, title, media_count, enabled, last_synced_at, last_error)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (ff["media_id"], ff["title"], int(ff["media_count"]), int(ff["enabled"]), int(ff["last_synced_at"]), ff["last_error"]),
                )
                if cur.rowcount > 0:
                    imported_favs += 1

        dst.commit()
    finally:
        src.close()
        dst.close()

    return {
        "ok": True,
        "imported_targets": imported_videos,
        "imported_signals": imported_signals,
        "imported_cursors": imported_cursors,
        "imported_favs": imported_favs,
    }


# ===== Private Message (PM) Watch Rules & Matched Messages =====

def row_to_pm_rule(r: sqlite3.Row) -> dict:
    d = dict(r)
    try:
        d["target_uids"] = [int(x) for x in json.loads(d.pop("target_uids_json") or "[]") if str(x).isdigit()]
    except Exception:
        d["target_uids"] = []
    try:
        d["target_meta"] = json.loads(d.pop("target_meta_json") or "{}")
    except Exception:
        d["target_meta"] = {}
    for bf in ("enabled", "muted", "official_only", "require_links", "only_after_my_msg", "baseline_done"):
        d[bf] = bool(d.get(bf, 0))
    for nf in ("min_followers", "max_followers", "min_level", "max_level", "date_from", "date_to"):
        d[nf] = int(d.get(nf) or 0)
    return d


def row_to_pm_message(r: sqlite3.Row) -> dict:
    d = dict(r)
    for jf, fb in (("images_json", []), ("clues_json", {}), ("matched_reasons_json", [])):
        try:
            d[jf.replace("_json", "")] = json.loads(d.pop(jf) or json.dumps(fb))
        except Exception:
            d[jf.replace("_json", "")] = fb
    d["is_baseline"] = bool(d.get("is_baseline", 0))
    d["is_read"] = bool(d.get("is_read", 0))
    d["talker_id"] = int(d.get("talker_id") or 0)
    d["sender_uid"] = int(d.get("sender_uid") or 0)
    d["sender_followers"] = int(d.get("sender_followers") if d.get("sender_followers") is not None else -1)
    d["sender_level"] = int(d.get("sender_level") or 0)
    return d


def list_pm_rules_with_counts(db_path: Path | None = None) -> list[dict]:
    conn = get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT r.*,
              (SELECT COUNT(*) FROM pm_messages m WHERE m.rule_id = r.id AND m.is_baseline = 0 AND m.is_read = 0) AS unread_count,
              (SELECT COUNT(*) FROM pm_messages m WHERE m.rule_id = r.id AND m.is_baseline = 0) AS new_total_count,
              (SELECT COUNT(*) FROM pm_messages m WHERE m.rule_id = r.id) AS total_msg_count
            FROM pm_rules r
            ORDER BY
              r.enabled DESC,
              unread_count DESC,
              r.last_match_at DESC,
              r.created_at DESC
            """
        ).fetchall()
        return [row_to_pm_rule(r) for r in rows]
    finally:
        conn.close()


def get_pm_rule_detail(rule_id: str, db_path: Path | None = None, limit: int = 200) -> dict | None:
    conn = get_conn(db_path)
    try:
        rrow = conn.execute("SELECT * FROM pm_rules WHERE id = ?", (rule_id,)).fetchone()
        if not rrow:
            return None
        rule = row_to_pm_rule(rrow)
        mrows = conn.execute(
            """
            SELECT * FROM pm_messages
            WHERE rule_id = ?
            ORDER BY is_baseline ASC, source_ts DESC, id DESC
            LIMIT ?
            """,
            (rule_id, int(limit)),
        ).fetchall()
        msgs = [row_to_pm_message(m) for m in mrows]
        rule["messages"] = msgs
        rule["unread_count"] = sum(1 for m in msgs if (not m["is_baseline"] and not m["is_read"]))
        rule["new_total_count"] = sum(1 for m in msgs if not m["is_baseline"])
        rule["total_msg_count"] = len(msgs)
        return rule
    finally:
        conn.close()


def upsert_pm_rule(rule: dict, db_path: Path | None = None) -> dict:
    now = now_ts()
    rid = str(rule.get("id") or "").strip()
    if not rid:
        raise ValueError("缺少私信规则 ID")
    conn = get_conn(db_path)
    try:
        existing = conn.execute("SELECT created_at, baseline_done, last_checked_at, last_match_at FROM pm_rules WHERE id = ?", (rid,)).fetchone()
        created_at = int(existing["created_at"]) if existing else now
        baseline_done = int(rule["baseline_done"]) if "baseline_done" in rule else (int(existing["baseline_done"]) if existing else 0)
        last_checked_at = int(existing["last_checked_at"]) if existing else 0
        last_match_at = int(existing["last_match_at"]) if existing else 0
        uids = [int(x) for x in (rule.get("target_uids") or []) if str(x).isdigit() and int(x) > 0]
        meta = rule.get("target_meta") if isinstance(rule.get("target_meta"), dict) else {}
        conn.execute(
            """
            INSERT INTO pm_rules (
                id, mode, name, enabled, muted, target_uids_json, target_meta_json,
                relation_scope, min_followers, max_followers, min_level, max_level,
                official_only, keywords, exclude_keywords, require_links, only_after_my_msg,
                time_window_start, time_window_end, date_from, date_to, preset_id, note,
                baseline_done, created_at, updated_at, last_checked_at, last_match_at, last_error
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
            ON CONFLICT(id) DO UPDATE SET
                mode = excluded.mode,
                name = excluded.name,
                enabled = excluded.enabled,
                muted = excluded.muted,
                target_uids_json = excluded.target_uids_json,
                target_meta_json = excluded.target_meta_json,
                relation_scope = excluded.relation_scope,
                min_followers = excluded.min_followers,
                max_followers = excluded.max_followers,
                min_level = excluded.min_level,
                max_level = excluded.max_level,
                official_only = excluded.official_only,
                keywords = excluded.keywords,
                exclude_keywords = excluded.exclude_keywords,
                require_links = excluded.require_links,
                only_after_my_msg = excluded.only_after_my_msg,
                time_window_start = excluded.time_window_start,
                time_window_end = excluded.time_window_end,
                date_from = excluded.date_from,
                date_to = excluded.date_to,
                preset_id = excluded.preset_id,
                note = excluded.note,
                baseline_done = excluded.baseline_done,
                updated_at = excluded.updated_at
            """,
            (
                rid,
                "person" if rule.get("mode") == "person" else "rule",
                str(rule.get("name") or "").strip()[:80] or "私信筛选规则",
                1 if rule.get("enabled", True) else 0,
                1 if rule.get("muted", False) else 0,
                json.dumps(uids, ensure_ascii=False),
                json.dumps(meta, ensure_ascii=False),
                str(rule.get("relation_scope") or "all"),
                max(0, int(rule.get("min_followers") or 0)),
                max(0, int(rule.get("max_followers") or 0)),
                max(0, min(6, int(rule.get("min_level") or 0))),
                max(0, min(6, int(rule.get("max_level") if rule.get("max_level") is not None else 6))),
                1 if rule.get("official_only") else 0,
                str(rule.get("keywords") or "").strip()[:600],
                str(rule.get("exclude_keywords") or "").strip()[:600],
                1 if rule.get("require_links") else 0,
                1 if rule.get("only_after_my_msg") else 0,
                str(rule.get("time_window_start") or "").strip()[:5],
                str(rule.get("time_window_end") or "").strip()[:5],
                max(0, int(rule.get("date_from") or 0)),
                max(0, int(rule.get("date_to") or 0)),
                str(rule.get("preset_id") or "").strip()[:40],
                str(rule.get("note") or "").strip()[:400],
                baseline_done,
                created_at,
                now,
                last_checked_at,
                last_match_at,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    detail = get_pm_rule_detail(rid, db_path)
    if not detail:
        raise RuntimeError("保存私信规则失败")
    return detail


def delete_pm_rule(rule_id: str, db_path: Path | None = None) -> bool:
    conn = get_conn(db_path)
    try:
        cur = conn.execute("DELETE FROM pm_rules WHERE id = ?", (rule_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def insert_pm_message_if_new(conn: sqlite3.Connection, rec: dict) -> int:
    cur = conn.execute(
        """
        INSERT OR IGNORE INTO pm_messages (
            rule_id, fingerprint, talker_id, sender_uid, sender_name, sender_face,
            sender_followers, sender_level, sender_official, relation_label,
            session_type, msg_key, msg_seqno, msg_type, content,
            images_json, clues_json, matched_reasons_json,
            is_baseline, is_read, notify_status, jump_url, source_ts, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rec["rule_id"],
            rec["fingerprint"],
            int(rec["talker_id"]),
            int(rec["sender_uid"]),
            str(rec.get("sender_name") or ""),
            str(rec.get("sender_face") or ""),
            int(rec.get("sender_followers") if rec.get("sender_followers") is not None else -1),
            int(rec.get("sender_level") or 0),
            str(rec.get("sender_official") or ""),
            str(rec.get("relation_label") or ""),
            int(rec.get("session_type") or 1),
            str(rec.get("msg_key") or ""),
            int(rec.get("msg_seqno") or 0),
            int(rec.get("msg_type") or 1),
            str(rec.get("content") or ""),
            json.dumps(rec.get("images") or [], ensure_ascii=False),
            json.dumps(rec.get("clues") or {}, ensure_ascii=False),
            json.dumps(rec.get("matched_reasons") or [], ensure_ascii=False),
            1 if rec.get("is_baseline") else 0,
            1 if rec.get("is_baseline") else 0,
            str(rec.get("notify_status") or ("baseline" if rec.get("is_baseline") else "pending")),
            str(rec.get("jump_url") or ""),
            int(rec.get("source_ts") or now_ts()),
            now_ts(),
        ),
    )
    return int(cur.lastrowid or 0) if cur.rowcount > 0 else 0


def get_pm_unread_total(db_path: Path | None = None) -> int:
    conn = get_conn(db_path)
    try:
        row = conn.execute("SELECT COUNT(*) FROM pm_messages WHERE is_baseline = 0 AND is_read = 0").fetchone()
        return int(row[0] or 0) if row else 0
    finally:
        conn.close()


def get_cached_pm_user(conn: sqlite3.Connection, uid: int, ttl_sec: int = 21600) -> dict | None:
    row = conn.execute("SELECT * FROM pm_user_cache WHERE uid = ?", (int(uid),)).fetchone()
    if not row:
        return None
    if now_ts() - int(row["updated_at"] or 0) > ttl_sec:
        return None
    return dict(row)


def upsert_cached_pm_user(conn: sqlite3.Connection, info: dict) -> None:
    uid = int(info.get("uid") or 0)
    if not uid:
        return
    existing = conn.execute("SELECT * FROM pm_user_cache WHERE uid = ?", (uid,)).fetchone()
    old = dict(existing) if existing else {}
    conn.execute(
        """
        INSERT INTO pm_user_cache (
            uid, name, face, followers, level, official_type, official_title,
            relation_attr, be_relation_attr, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(uid) DO UPDATE SET
            name = excluded.name,
            face = excluded.face,
            followers = excluded.followers,
            level = excluded.level,
            official_type = excluded.official_type,
            official_title = excluded.official_title,
            relation_attr = excluded.relation_attr,
            be_relation_attr = excluded.be_relation_attr,
            updated_at = excluded.updated_at
        """,
        (
            uid,
            str(info.get("name") or old.get("name") or ""),
            str(info.get("face") or old.get("face") or ""),
            int(info["followers"]) if info.get("followers", -1) >= 0 else int(old.get("followers", -1)),
            int(info["level"]) if int(info.get("level") or 0) > 0 else int(old.get("level") or 0),
            int(info["official_type"]) if info.get("official_type", -2) >= -1 else int(old.get("official_type", -1)),
            str(info["official_title"]) if "official_title" in info and info["official_title"] is not None else str(old.get("official_title") or ""),
            int(info["relation_attr"]) if info.get("relation_attr", -1) >= 0 else int(old.get("relation_attr", -1)),
            int(info["be_relation_attr"]) if info.get("be_relation_attr", -1) >= 0 else int(old.get("be_relation_attr", -1)),
            now_ts(),
        ),
    )
