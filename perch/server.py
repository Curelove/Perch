"""Perch local HTTP API & static UI server (100% pure Python stdlib)."""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from perch import APP_NAME, APP_VERSION, SERVICE_SIGNATURE
from perch import app_sources, auth, bili_api, clues, db, network, notifiers, paths, pm_engine, scanner, weixin_ilink
from perch.scheduler import BackgroundScheduler

_SCAN_LOCK = threading.Lock()
_SCAN_IN_PROGRESS = False
_AUTH_CACHE_LOCK = threading.Lock()
_AUTH_CACHE: dict = {"data": None, "fetched_at": 0.0}
_SERVER_REF: dict[str, ThreadingHTTPServer | None] = {"server": None}


def _get_cached_auth(force: bool = False) -> dict:
    now = time.time()
    with _AUTH_CACHE_LOCK:
        if (not force) and _AUTH_CACHE["data"] and now - float(_AUTH_CACHE["fetched_at"]) < 90:
            return _AUTH_CACHE["data"]
    data = auth.check_auth_status()
    with _AUTH_CACHE_LOCK:
        _AUTH_CACHE["data"] = data
        _AUTH_CACHE["fetched_at"] = now
    return data


def _invalidate_auth_cache() -> None:
    with _AUTH_CACHE_LOCK:
        _AUTH_CACHE["data"] = None
        _AUTH_CACHE["fetched_at"] = 0.0


def _apply_network_from_settings(settings: dict) -> None:
    network.configure_network(
        mode=str(settings.get("network_mode") or "system"),
        custom_proxy=str(settings.get("custom_proxy") or ""),
    )


def _read_body_json(handler: BaseHTTPRequestHandler) -> dict:
    clen = int(handler.headers.get("Content-Length") or 0)
    if clen <= 0:
        return {}
    if clen > 2 * 1024 * 1024:
        handler.close_connection = True
        raise ValueError("请求过大")
    raw = handler.rfile.read(clen)
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8", errors="replace"))


def _folder_views(conn):
    # Read the owner and rows from the same transaction, including old databases.
    values = {k: json.loads(v) for k, v in conn.execute(
        "SELECT key,value_json FROM settings WHERE key LIKE 'fav_lookup_%'")}
    uid = str(values.get("fav_lookup_uid") or "")
    ids = values.get("fav_lookup_ids")
    wanted = set(ids) if isinstance(ids, list) else None
    rows = conn.execute("""SELECT * FROM fav_folders WHERE enabled=1 OR owner_uid=?
        ORDER BY enabled DESC, media_count DESC, title, media_id""", (int(uid) if uid.isdigit() else 0,))
    current, enabled = [], []
    for row in rows:
        item = dict(row, enabled=bool(row["enabled"]), is_public=bool(row["is_public"]))
        if item["enabled"]:
            enabled.append(item)
        if (str(row["owner_uid"] or "") == uid and (uid or values.get("fav_lookup_fid"))
                and (wanted is None or row["media_id"] in wanted)):
            current.append(item)
    return current, enabled, values


def _get_bootstrap_payload(*, include_apps: bool = False) -> dict:
    db.init_db()
    targets = db.list_targets_with_counts()
    settings = db.get_settings()
    channels = db.list_notify_channels()

    conn = db.get_conn()
    try:
        conn.execute("BEGIN")
        fav_folders, synced_folders, lookup = _folder_views(conn)
        settings.update(lookup)
        log_rows = conn.execute("SELECT * FROM notify_logs ORDER BY id DESC LIMIT 15").fetchall()
        notify_logs = [dict(r) for r in log_rows]
        run_row = conn.execute("SELECT * FROM poll_runs ORDER BY id DESC LIMIT 1").fetchone()
        last_poll_run = dict(run_row) if run_row else None
    finally:
        conn.close()

    with _AUTH_CACHE_LOCK:
        auth_cached = _AUTH_CACHE["data"]

    unread_total = sum(int(t.get("unread_count") or 0) for t in targets)
    pm_rules = db.list_pm_rules_with_counts()
    pm_unread_total = sum(int(r.get("unread_count") or 0) for r in pm_rules)
    return {
        "ok": True,
        "app": APP_NAME,
        "service": SERVICE_SIGNATURE,
        "version": APP_VERSION,
        "targets": targets,
        "unread_total": unread_total,
        "pm_rules": pm_rules,
        "pm_presets": pm_engine.list_pm_presets(),
        "pm_unread_total": pm_unread_total,
        "app_sources": app_sources.list_sources_summary() if include_apps else [],
        "app_sources_available": include_apps,
        "weixin_status": weixin_ilink.get_status(),
        "settings": settings,
        "presets": list(clues.PRESETS.values()),
        "fav_folders": fav_folders,
        "synced_folders": synced_folders,
        "notify_channels": channels,
        "channel_catalog": notifiers.CHANNEL_CATALOG,
        "smtp_presets": notifiers.SMTP_PRESETS,
        "notify_logs": notify_logs,
        "last_poll_run": last_poll_run,
        "auth": auth_cached,
        "cooldown": scanner.get_cooldown_state(),
        "network": network.get_network_state(),
        "scan_busy": _SCAN_IN_PROGRESS,
        "data_dir": str(paths.get_data_dir()),
    }


def _serve_proxied_image(url: str, *, thumb: bool = True) -> tuple[bytes, str]:
    clean = network.normalize_bili_pic(url)
    if not network.is_allowed_bili_url(clean, allow_images=True):
        raise ValueError("仅允许代理 B 站图片域名")

    cache_dir = paths.get_cache_dir()
    key = hashlib.sha1(f"{clean}|thumb={thumb}".encode("utf-8")).hexdigest()[:20]
    cache_file = cache_dir / f"{key}.img"
    meta_file = cache_dir / f"{key}.ctype"
    if cache_file.exists() and cache_file.stat().st_size > 128:
        ctype = meta_file.read_text(encoding="utf-8").strip() if meta_file.exists() else "image/jpeg"
        return cache_file.read_bytes(), ctype

    fetch_url = clean
    if thumb and "@" not in clean and ".hdslb.com" in clean:
        fetch_url = f"{clean}@640w_400h_1c.webp"
    try:
        data, ctype = network.bili_get_bytes(fetch_url, timeout=10.0)
    except Exception:
        data, ctype = network.bili_get_bytes(clean, timeout=10.0)
    cache_file.write_bytes(data)
    meta_file.write_text(ctype, encoding="utf-8")
    return data, ctype


class PerchHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self) -> None:
        try:
            self.request.settimeout(30.0)
        except Exception:
            pass
        super().setup()

    def log_message(self, format: str, *args) -> None:
        return

    def parse_request(self):
        if not super().parse_request():
            return False
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        local = self.server.server_address[0] in {"127.0.0.1", "::1"}
        allowed = {"127.0.0.1", "localhost", "[::1]"}
        port = self.server.server_port
        req_path = urllib.parse.urlparse(self.path).path
        sec_fetch = str(self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if ((local and host not in {f"{h}:{port}" for h in allowed}
             and not (port == 80 and host in allowed))
                or (origin and origin.lower() not in {"http://" + host, "https://" + host})
                or (req_path.startswith("/api/") and sec_fetch in {"cross-site", "same-site"})):
            self.close_connection = True
            self.send_error(403, "Use the Perch window")
            return False
        return True

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        super().end_headers()

    def _send_json(self, obj: dict, status: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, data: bytes, ctype: str, status: int = 200, cache_control: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", cache_control)
        self.send_header("Content-Length", str(len(data)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _serve_static(self, rel_path: str) -> None:
        clean = rel_path.lstrip("/") or "index.html"
        target = (paths.UI_DIR / clean).resolve()
        if not target.is_relative_to(paths.UI_DIR.resolve()) or not target.is_file():
            self._send_json({"ok": False, "error": "Not found"}, status=404)
            return
        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif target.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix == ".svg":
            ctype = "image/svg+xml"
        else:
            ctype = ctype or "application/octet-stream"
        self._send_bytes(target.read_bytes(), ctype, status=200, cache_control="no-cache")

    def _bootstrap(self) -> dict:
        # Also used by scan, folder sync and legacy import responses.
        return _get_bootstrap_payload(include_apps=app_sources.can_read_apps(self))

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/api/apps" or path.startswith("/api/apps/"):
                app_sources.handle_http(self, "GET", path, qs)
                return

            if path == "/favicon.ico":
                self._send_bytes(b"", "image/x-icon", status=204, cache_control="public, max-age=86400")
                return

            if path == "/api/health":
                targets = db.list_targets_with_counts()
                video_unread = sum(int(t.get("unread_count") or 0) for t in targets)
                pm_unread = db.get_pm_unread_total()
                include_apps = app_sources.can_read_apps(self, allow_host=True)
                app_unread = app_sources.get_app_unread_total() if include_apps else 0
                unread_total = video_unread + pm_unread + app_unread
                settings = db.get_settings()
                instance_id = getattr(self.server, "instance_id", "")
                self._send_json({
                    "ok": True,
                    "app": APP_NAME,
                    "service": SERVICE_SIGNATURE,
                    "version": APP_VERSION,
                    "pid": os.getpid(),
                    **({"instance_id": instance_id} if instance_id else {}),
                    "port": self.server.server_port,
                    "unread_total": unread_total,
                    "app_unread_total": app_unread,
                    "watching_count": sum(1 for t in targets if t.get("status") == "watching"),
                    "scheduler_paused": bool(settings.get("scheduler_paused", False)),
                    "close_to_tray": bool(settings.get("close_to_tray", True)),
                })
                return

            if path == "/rss.xml":
                xml_data = notifiers.build_rss_xml().encode("utf-8")
                self._send_bytes(xml_data, "application/rss+xml; charset=utf-8", status=200, cache_control="no-cache")
                return

            if path == "/api/host/events":
                after_seq = int(qs.get("after", ["0"])[0] or 0)
                targets = db.list_targets_with_counts()
                video_unread = sum(int(t.get("unread_count") or 0) for t in targets)
                pm_unread = db.get_pm_unread_total()
                include_apps = app_sources.can_read_apps(self, allow_host=True)
                events, latest = notifiers.pop_host_events_since(after_seq)
                if not include_apps:
                    events = [event for event in events if event["category"] != "app"]
                app_unread = app_sources.get_app_unread_total() if include_apps else 0
                settings = db.get_settings()
                self._send_json({
                    "ok": True,
                    "events": events,
                    "latest_seq": latest,
                    "unread_total": video_unread + pm_unread + app_unread,
                    "video_unread_total": video_unread,
                    "pm_unread_total": pm_unread,
                    "app_unread_total": app_unread,
                    "watching_count": sum(1 for t in targets if t.get("status") == "watching"),
                    "scheduler_paused": bool(settings.get("scheduler_paused", False)),
                    "close_to_tray": bool(settings.get("close_to_tray", True)),
                    "desktop_dnd": bool(settings.get("desktop_dnd", False)),
                    "desktop_sound": bool(settings.get("desktop_sound", True)),
                    "theme": str(settings.get("theme") or "light"),
                })
                return

            if path == "/api/weixin/status":
                self._send_json({"ok": True, "weixin": weixin_ilink.get_status()})
                return

            if path == "/api/weixin/qr/poll":
                qrcode = qs.get("qrcode", [""])[0]
                res = weixin_ilink.poll_qr_login(qrcode)
                self._send_json(res)
                return

            if path == "/api/pm/rules":
                self._send_json({
                    "ok": True,
                    "rules": db.list_pm_rules_with_counts(),
                    "presets": pm_engine.list_pm_presets(),
                    "unread_total": db.get_pm_unread_total(),
                })
                return

            if path == "/api/pm/contacts":
                limit = int(qs.get("limit", ["30"])[0] or 30)
                contacts = pm_engine.fetch_recent_pm_contacts(limit=limit)
                self._send_json({"ok": True, "contacts": contacts})
                return

            if path.startswith("/api/pm/rules/"):
                rid = urllib.parse.unquote(path[len("/api/pm/rules/"):]).strip("/")
                detail = db.get_pm_rule_detail(rid)
                if not detail:
                    self._send_json({"ok": False, "error": "未找到该条私信规则"}, status=404)
                    return
                self._send_json({"ok": True, "rule": detail})
                return

            if path == "/api/bootstrap":
                self._send_json(self._bootstrap())
                return

            if path == "/api/auth":
                force = qs.get("force", ["0"])[0] == "1"
                self._send_json({"ok": True, "auth": _get_cached_auth(force=force)})
                return

            if path == "/api/auth/qr/poll":
                qr_key = qs.get("key", [""])[0]
                res = auth.poll_qr_login(qr_key)
                if res.get("status") == "done":
                    _invalidate_auth_cache()
                self._send_json(res)
                return

            if path in ("/api/image", "/api/cover"):
                raw_url = qs.get("url", [""])[0]
                thumb = qs.get("full", ["0"])[0] != "1"
                data, ctype = _serve_proxied_image(raw_url, thumb=thumb)
                self._send_bytes(data, ctype, status=200, cache_control="public, max-age=86400")
                return

            if path == "/api/users/search":
                q = qs.get("q", [""])[0].strip()
                fid_direct = bili_api.extract_fav_media_id_from_text(q)
                if fid_direct:
                    folders = scanner.add_fav_folder_by_media_id(fid_direct)
                    self._send_json({"ok": True, "uid": 0, "media_id": fid_direct, "fav_folders": folders, "users": []})
                    return
                uid_direct = bili_api.extract_uid_from_text(q)
                if uid_direct:
                    self._send_json({"ok": True, "uid": uid_direct, "users": []})
                    return
                users = bili_api.search_users_by_nickname(q, limit=8)
                self._send_json({"ok": True, "uid": 0, "users": users})
                return

            if path == "/api/fav-folders":
                fid_str = qs.get("fid", [""])[0].strip() or qs.get("media_id", [""])[0].strip()
                if fid_str:
                    fid_clean = bili_api.extract_fav_media_id_from_text(fid_str) or fid_str
                    folders = scanner.add_fav_folder_by_media_id(fid_clean)
                    self._send_json({"ok": True, "fav_folders": folders})
                    return
                uid_str = qs.get("uid", [""])[0].strip()
                uname = qs.get("uname", [""])[0].strip()
                if uid_str:
                    fid_in_uid = bili_api.extract_fav_media_id_from_text(uid_str)
                    if fid_in_uid:
                        folders = scanner.add_fav_folder_by_media_id(fid_in_uid)
                        self._send_json({"ok": True, "fav_folders": folders})
                        return
                    uid = bili_api.extract_uid_from_text(uid_str)
                    if not uid:
                        self._send_json({"ok": False, "error": "未能识别有效的 UID、空间链接或收藏夹链接"}, status=400)
                        return
                    folders = scanner.lookup_fav_folders_for_uid(uid, owner_name=uname)
                    self._send_json({"ok": True, "fav_folders": folders})
                    return

                refresh = qs.get("refresh", ["0"])[0] == "1"
                if refresh:
                    st = db.get_settings()
                    if st.get("fav_lookup_fid"):
                        folders = scanner.add_fav_folder_by_media_id(st["fav_lookup_fid"])
                        self._send_json({"ok": True, "fav_folders": folders})
                        return
                    saved_uid = str(st.get("fav_lookup_uid") or "").strip()
                    cred = auth.load_session()
                    target_uid = int(saved_uid) if saved_uid.isdigit() else (int(cred.get("dedeuserid") or 0) if cred else 0)
                    if not target_uid:
                        self._send_json({"ok": False, "error": "请先输入 B 站昵称或 UID 查找公开收藏夹"}, status=400)
                        return
                    folders = scanner.lookup_fav_folders_for_uid(target_uid, owner_name=str(st.get("fav_lookup_name") or ""))
                    self._send_json({"ok": True, "fav_folders": folders})
                    return

                conn = db.get_conn()
                try:
                    conn.execute("BEGIN")
                    folders, synced, _ = _folder_views(conn)
                finally:
                    conn.close()
                self._send_json({"ok": True, "fav_folders": folders, "synced_folders": synced})
                return

            if path == "/api/notifiers":
                self._send_json({
                    "ok": True,
                    "channels": db.list_notify_channels(),
                    "catalog": notifiers.CHANNEL_CATALOG,
                    "smtp_presets": notifiers.SMTP_PRESETS,
                })
                return

            if path.startswith("/api/targets/"):
                tkey = urllib.parse.unquote(path[len("/api/targets/"):]).strip("/")
                detail = db.get_target_detail(tkey)
                if not detail:
                    self._send_json({"ok": False, "error": "未找到该条记录"}, status=404)
                    return
                detail["resources"] = scanner.collect_target_resources(detail)
                detail["copy_summary"] = scanner.build_copy_summary(detail)
                self._send_json({"ok": True, "target": detail})
                return

            if path == "/" or not path.startswith("/api/"):
                self._serve_static(path)
                return

            self._send_json({"ok": False, "error": f"未知接口：{path}"}, status=404)
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=500)

    def do_POST(self) -> None:
        global _SCAN_IN_PROGRESS
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            if path == "/api/apps" or path.startswith("/api/apps/"):
                app_sources.handle_http(self, "POST", path, {})
                return

            body = _read_body_json(self)

            if path == "/api/app-update":
                from . import app_update
                if self.headers.get_content_type() != "application/json" or self.server.server_address[0] not in ("127.0.0.1", "::1"):
                    self._send_json({"ok": False, "error": "仅限本机客户端"}, status=403)
                    return
                self._send_json(app_update.handle(body))
                return

            if path == "/api/targets":
                raw_input = str(body.get("input") or body.get("url") or body.get("bvid") or "").strip()
                watch_note = str(body.get("watch_note") or "").strip()
                preset_id = str(body.get("preset_id") or "").strip()
                res = scanner.add_target(raw_input, watch_note=watch_note, preset_id=preset_id, scan_now=True)
                detail = res.get("target")
                if detail:
                    detail["resources"] = scanner.collect_target_resources(detail)
                    detail["copy_summary"] = scanner.build_copy_summary(detail)
                self._send_json(res)
                return

            if path == "/api/scan-all":
                if not _SCAN_LOCK.acquire(blocking=False):
                    self._send_json({"ok": False, "error": "正在检查中，请稍等片刻"}, status=409)
                    return
                _SCAN_IN_PROGRESS = True
                try:
                    sync_favs = bool(body.get("sync_favs", True))
                    poll_res = scanner.poll_all_watching(trigger="manual", only_due=False, sync_favs=sync_favs)
                    notify_res = notifiers.flush_pending_notifications()
                    self._send_json({
                        "ok": True,
                        "poll": poll_res,
                        "notify": notify_res,
                        "bootstrap": self._bootstrap(),
                    })
                finally:
                    _SCAN_IN_PROGRESS = False
                    _SCAN_LOCK.release()
                return

            if path.startswith("/api/targets/") and path.endswith("/scan"):
                tkey = urllib.parse.unquote(path[len("/api/targets/"):-len("/scan")]).strip("/")
                res = scanner.scan_target(tkey)
                notify_res = notifiers.flush_pending_notifications()
                detail = db.get_target_detail(tkey)
                if detail:
                    detail["resources"] = scanner.collect_target_resources(detail)
                    detail["copy_summary"] = scanner.build_copy_summary(detail)
                self._send_json({"ok": res.get("ok", True), "scan": res, "notify": notify_res, "target": detail})
                return

            if path.startswith("/api/targets/") and path.endswith("/read-all"):
                tkey = urllib.parse.unquote(path[len("/api/targets/"):-len("/read-all")]).strip("/")
                conn = db.get_conn()
                try:
                    conn.execute("UPDATE signals SET is_read = 1 WHERE target_key = ? AND is_read = 0", (tkey,))
                    conn.commit()
                finally:
                    conn.close()
                detail = db.get_target_detail(tkey)
                if detail:
                    detail["resources"] = scanner.collect_target_resources(detail)
                    detail["copy_summary"] = scanner.build_copy_summary(detail)
                self._send_json({"ok": True, "target": detail})
                return

            if path.startswith("/api/signals/") and path.endswith("/read"):
                sig_id = int(path[len("/api/signals/"):-len("/read")].strip("/"))
                is_read = 1 if body.get("is_read", True) else 0
                conn = db.get_conn()
                try:
                    conn.execute("UPDATE signals SET is_read = ? WHERE id = ?", (is_read, sig_id))
                    conn.commit()
                finally:
                    conn.close()
                self._send_json({"ok": True, "id": sig_id, "is_read": bool(is_read)})
                return

            if path == "/api/fav-folders/sync":
                res = scanner.sync_enabled_fav_folders()
                self._send_json({"ok": res.get("ok", True), "sync": res, "bootstrap": self._bootstrap()})
                return

            if path.startswith("/api/fav-folders/") and path.endswith("/toggle"):
                fid = urllib.parse.unquote(path[len("/api/fav-folders/"):-len("/toggle")]).strip("/")
                enabled = 1 if body.get("enabled") else 0
                conn = db.get_conn()
                try:
                    if not conn.execute("UPDATE fav_folders SET enabled = ? WHERE media_id = ?", (enabled, fid)).rowcount:
                        raise ValueError("未找到该收藏夹，请刷新后重试")
                    conn.commit()
                finally:
                    conn.close()
                sync_res = None
                if enabled and body.get("sync_now", True):
                    sync_res = scanner.sync_enabled_fav_folders(media_id=fid)
                self._send_json({"ok": True, "media_id": fid, "enabled": bool(enabled), "sync": sync_res})
                return

            if path == "/api/auth/qr/start":
                self._send_json(auth.start_qr_login())
                return

            if path == "/api/auth/logout":
                auth.clear_session()
                _invalidate_auth_cache()
                self._send_json({"ok": True, "auth": _get_cached_auth(force=True)})
                return

            if path == "/api/weixin/qr/start":
                self._send_json(weixin_ilink.start_qr_login())
                return

            if path == "/api/weixin/unbind":
                res = weixin_ilink.unbind()
                self._send_json({**res, "channels": db.list_notify_channels()})
                return

            if path == "/api/pm/rules":
                scan_now = bool(body.get("scan_now", True))
                res = pm_engine.create_or_update_rule(body, scan_now=scan_now)
                self._send_json({**res, "rules": db.list_pm_rules_with_counts()})
                return

            if path == "/api/pm/scan":
                only_rule = str(body.get("rule_id") or "").strip()
                res = pm_engine.poll_pm_rules(trigger="manual", only_rule_id=only_rule)
                notify_res = notifiers.flush_pending_pm_notifications()
                self._send_json({
                    "ok": True,
                    "scan": res,
                    "notify": notify_res,
                    "rules": db.list_pm_rules_with_counts(),
                    "unread_total": db.get_pm_unread_total(),
                })
                return

            if path.startswith("/api/pm/rules/") and path.endswith("/read-all"):
                rid = urllib.parse.unquote(path[len("/api/pm/rules/"):-len("/read-all")]).strip("/")
                conn = db.get_conn()
                try:
                    conn.execute("UPDATE pm_messages SET is_read = 1 WHERE rule_id = ? AND is_read = 0", (rid,))
                    conn.commit()
                finally:
                    conn.close()
                self._send_json({
                    "ok": True,
                    "rule": db.get_pm_rule_detail(rid),
                    "rules": db.list_pm_rules_with_counts(),
                })
                return

            if path.startswith("/api/pm/messages/") and path.endswith("/read"):
                mid = int(path[len("/api/pm/messages/"):-len("/read")].strip("/"))
                is_read = 1 if body.get("is_read", True) else 0
                conn = db.get_conn()
                try:
                    conn.execute("UPDATE pm_messages SET is_read = ? WHERE id = ?", (is_read, mid))
                    conn.commit()
                finally:
                    conn.close()
                self._send_json({"ok": True, "id": mid, "is_read": bool(is_read)})
                return

            if path == "/api/notifiers":
                ch_id = str(body.get("id") or "").strip()
                kind = str(body.get("kind") or "").strip()
                name = str(body.get("name") or "").strip()
                enabled = bool(body.get("enabled", True))
                cfg = body.get("config") if isinstance(body.get("config"), dict) else {}
                if not kind:
                    raise ValueError("缺少通知渠道类型")
                if not ch_id:
                    ch_id = f"{kind}_{int(time.time())}"
                if not name:
                    cat = next((c for c in notifiers.CHANNEL_CATALOG if c["kind"] == kind), None)
                    name = cat["name"] if cat else kind
                saved = db.upsert_notify_channel(ch_id, kind, name, enabled, cfg)
                self._send_json({"ok": True, "channel": saved, "channels": db.list_notify_channels()})
                return

            if path.startswith("/api/notifiers/") and path.endswith("/test"):
                ch_id = urllib.parse.unquote(path[len("/api/notifiers/"):-len("/test")]).strip("/")
                res = notifiers.send_test_channel(ch_id)
                self._send_json(res, status=200 if res.get("ok") else 502)
                return

            if path == "/api/settings":
                updated = db.update_settings({k: v for k, v in body.items() if not k.startswith("fav_lookup_")})
                _apply_network_from_settings(updated)
                self._send_json({"ok": True, "settings": updated, "network": network.get_network_state()})
                return

            if path == "/api/import-legacy":
                legacy_path = str(body.get("path") or "").strip()
                if not legacy_path:
                    raise ValueError("请提供旧版 radar.db 路径")
                res = db.import_legacy_radar_db(Path(legacy_path))
                self._send_json({**res, "bootstrap": self._bootstrap()})
                return

            if path == "/api/open-external":
                url = str(body.get("url") or "").strip()
                if not (url.startswith("https://") or url.startswith("http://")):
                    self._send_json({"ok": False, "error": "仅支持打开 http/https 链接"}, status=400)
                    return
                webbrowser.open(url)
                self._send_json({"ok": True})
                return

            if path == "/api/shutdown":
                self._send_json({"ok": True})
                srv = _SERVER_REF.get("server")
                if srv is not None:
                    threading.Thread(target=srv.shutdown, daemon=True).start()
                return

            self._send_json({"ok": False, "error": f"未知接口：{path}"}, status=404)
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=500)

    def do_PATCH(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/apps" or path.startswith("/api/apps/"):
                app_sources.handle_http(self, "PATCH", path, {})
                return

            body = _read_body_json(self)
            if path.startswith("/api/targets/"):
                tkey = urllib.parse.unquote(path[len("/api/targets/"):]).strip("/")
                allowed: dict[str, object] = {}
                if "watch_note" in body:
                    allowed["watch_note"] = str(body["watch_note"]).strip()[:400]
                if "status" in body and body["status"] in ("watching", "found", "paused"):
                    allowed["status"] = body["status"]
                if "monitor_up_dynamics" in body:
                    allowed["monitor_up_dynamics"] = 1 if body["monitor_up_dynamics"] else 0
                if "up_only" in body:
                    allowed["up_only"] = 1 if body["up_only"] else 0
                if "deep_scan" in body:
                    allowed["deep_scan"] = 1 if body["deep_scan"] else 0
                if "preset_id" in body:
                    allowed["preset_id"] = str(body["preset_id"] or "").strip()
                if "custom_keywords" in body:
                    allowed["custom_keywords"] = str(body["custom_keywords"] or "").strip()[:500]
                if not allowed:
                    self._send_json({"ok": False, "error": "没有可更新的字段"}, status=400)
                    return
                allowed["updated_at"] = db.now_ts()
                sets = ", ".join(f"{k} = ?" for k in allowed.keys())
                vals = list(allowed.values()) + [tkey]
                conn = db.get_conn()
                try:
                    cur = conn.execute(f"UPDATE targets SET {sets} WHERE target_key = ?", vals)
                    conn.commit()
                    if cur.rowcount == 0:
                        self._send_json({"ok": False, "error": "未找到记录"}, status=404)
                        return
                finally:
                    conn.close()
                detail = db.get_target_detail(tkey)
                if detail:
                    detail["resources"] = scanner.collect_target_resources(detail)
                    detail["copy_summary"] = scanner.build_copy_summary(detail)
                self._send_json({"ok": True, "target": detail})
                return
            if path.startswith("/api/pm/rules/"):
                rid = urllib.parse.unquote(path[len("/api/pm/rules/"):]).strip("/")
                existing = db.get_pm_rule_detail(rid)
                if not existing:
                    self._send_json({"ok": False, "error": "未找到该条私信规则"}, status=404)
                    return
                merged = dict(existing)
                merged.pop("messages", None)
                for k in (
                    "name", "enabled", "muted", "mode", "target_uids", "target_meta",
                    "relation_scope", "min_followers", "max_followers", "min_level", "max_level",
                    "official_only", "keywords", "exclude_keywords", "require_links",
                    "only_after_my_msg", "time_window_start", "time_window_end",
                    "date_from", "date_to", "preset_id", "note",
                ):
                    if k in body:
                        merged[k] = body[k]
                saved = db.upsert_pm_rule(merged)
                self._send_json({"ok": True, "rule": saved, "rules": db.list_pm_rules_with_counts()})
                return
            self._send_json({"ok": False, "error": f"未知接口：{path}"}, status=404)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=500)

    def do_DELETE(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/apps" or path.startswith("/api/apps/"):
                app_sources.handle_http(self, "DELETE", path, {})
                return

            if path.startswith("/api/targets/"):
                tkey = urllib.parse.unquote(path[len("/api/targets/"):]).strip("/")
                conn = db.get_conn()
                try:
                    conn.execute("DELETE FROM targets WHERE target_key = ?", (tkey,))
                    conn.commit()
                finally:
                    conn.close()
                self._send_json({"ok": True, "target_key": tkey})
                return
            if path.startswith("/api/notifiers/"):
                ch_id = urllib.parse.unquote(path[len("/api/notifiers/"):]).strip("/")
                db.delete_notify_channel(ch_id)
                self._send_json({"ok": True, "channels": db.list_notify_channels()})
                return
            if path.startswith("/api/pm/rules/"):
                rid = urllib.parse.unquote(path[len("/api/pm/rules/"):]).strip("/")
                db.delete_pm_rule(rid)
                self._send_json({"ok": True, "id": rid, "rules": db.list_pm_rules_with_counts()})
                return
            self._send_json({"ok": False, "error": f"未知接口：{path}"}, status=404)
        except ValueError as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, status=500)


def run_server(*, host: str = "127.0.0.1", port: int = 18968, no_scheduler: bool = False) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    # None is standalone Web mode. A desktop host without a session fails closed.
    app_session = os.environ.pop("PERCH_APP_SESSION", "") if os.environ.get("PERCH_DESKTOP_HOST") else None
    db.init_db()
    settings = db.get_settings()
    _apply_network_from_settings(settings)

    threading.Thread(target=lambda: _get_cached_auth(force=True), daemon=True).start()
    weixin_ilink.ensure_poller_running()

    sched = BackgroundScheduler(_SCAN_LOCK)
    if not no_scheduler:
        sched.start()

    server = ThreadingHTTPServer((host, port), PerchHandler)
    server.app_session = app_session
    # Optional, non-secret launch marker for a host or an isolated test runner.
    server.instance_id = os.environ.pop("PERCH_INSTANCE_ID", "")
    _SERVER_REF["server"] = server
    actual_port = server.server_port
    print(
        json.dumps(
            {
                "ok": True,
                "app": APP_NAME,
                "service": SERVICE_SIGNATURE,
                "version": APP_VERSION,
                "url": f"http://{host}:{actual_port}/",
                "port": actual_port,
                "data_dir": str(paths.get_data_dir()),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        weixin_ilink.stop_poller()
        sched.stop()
        server.server_close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Perch 本地服务")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PERCH_PORT") or 18968))
    parser.add_argument("--host", default=os.environ.get("PERCH_HOST") or "127.0.0.1")
    parser.add_argument("--no-scheduler", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    return run_server(host=args.host, port=args.port, no_scheduler=args.no_scheduler)


if __name__ == "__main__":
    raise SystemExit(main())
