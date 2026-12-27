"""WeChat official iLink Bot API integration (ilinkai.weixin.qq.com) — zero third-party relay.

Security & protocol honesty:
- Uses Tencent's official iLink QR login (get_bot_qrcode / get_qrcode_status) + DPAPI local encryption.
- Runs a lightweight background long-poll thread (/ilink/bot/getupdates) while bound & enabled so
  whenever the user messages the bot in WeChat, Perch automatically refreshes `context_token`
  and can reply with live unread summaries ("状态" / "未读").
- Explicitly surfaces iLink's protocol constraint: proactive outbound pushes depend on the latest
  `context_token` (~20-30 min active window after the user's last message to the bot).
"""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from perch import auth, db, paths, qr_svg

DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
CHANNEL_VERSION = "2.4.8"
_TRUSTED_ILINK_HOSTS = ("ilinkai.weixin.qq.com", "weixin.qq.com")

_STATE_LOCK = threading.Lock()
_POLLER_STOP = threading.Event()
_POLLER_THREAD: threading.Thread | None = None
_LAST_POLLER_ERROR = ""


def _random_wechat_uin() -> str:
    n = random.randint(1, 0xFFFFFFFF)
    return base64.b64encode(str(n).encode("ascii")).decode("ascii")


def _is_trusted_baseurl(url: str) -> bool:
    u = urllib.parse.urlsplit(str(url or "").strip())
    if u.scheme != "https":
        return False
    host = (u.hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _TRUSTED_ILINK_HOSTS)


def _normalize_baseurl(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    if u and _is_trusted_baseurl(u):
        return u
    return DEFAULT_BASE_URL


def _ilink_headers(bot_token: str = "") -> dict[str, str]:
    hdrs = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "Perch/2.0",
        "X-WECHAT-UIN": _random_wechat_uin(),
    }
    if bot_token:
        hdrs["AuthorizationType"] = "ilink_bot_token"
        hdrs["Authorization"] = f"Bearer {bot_token}"
    return hdrs


def _ilink_get(url: str, *, bot_token: str = "", timeout: float = 12.0) -> dict:
    req = urllib.request.Request(url, headers=_ilink_headers(bot_token), method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(500_000).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _ilink_post(url: str, payload: dict, *, bot_token: str = "", timeout: float = 15.0) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=_ilink_headers(bot_token), method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(500_000).decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


# ===== DPAPI-Encrypted State Store =====

def load_state(store_path: Path | None = None) -> dict | None:
    target = store_path or paths.get_weixin_store_path()
    if not target.exists():
        return None
    try:
        raw = auth._dpapi_unprotect(target.read_bytes())
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict) and data.get("bot_token"):
            return data
    except Exception:
        return None
    return None


def save_state(state: dict, store_path: Path | None = None) -> Path:
    target = store_path or paths.get_weixin_store_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "bot_token": str(state.get("bot_token") or "").strip(),
        "baseurl": _normalize_baseurl(str(state.get("baseurl") or DEFAULT_BASE_URL)),
        "ilink_bot_id": str(state.get("ilink_bot_id") or "").strip(),
        "ilink_user_id": str(state.get("ilink_user_id") or "").strip(),
        "context_token": str(state.get("context_token") or "").strip(),
        "context_updated_at": int(state.get("context_updated_at") or 0),
        "get_updates_buf": str(state.get("get_updates_buf") or ""),
        "saved_at": int(state.get("saved_at") or time.time()),
    }
    if not clean["bot_token"]:
        raise ValueError("缺少微信机器人令牌")
    blob = auth._dpapi_protect(json.dumps(clean, ensure_ascii=False).encode("utf-8"))
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(blob)
    if os.name != "nt":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    tmp.replace(target)
    return target


def clear_state(store_path: Path | None = None) -> bool:
    target = store_path or paths.get_weixin_store_path()
    if target.exists():
        target.unlink(missing_ok=True)
        return True
    return False


def get_status(store_path: Path | None = None) -> dict:
    st = load_state(store_path)
    if not st:
        return {
            "bound": False,
            "bot_id": "",
            "user_id": "",
            "has_context": False,
            "context_updated_at": 0,
            "context_age_sec": -1,
            "context_likely_active": False,
            "poller_running": bool(_POLLER_THREAD and _POLLER_THREAD.is_alive()),
            "last_error": _LAST_POLLER_ERROR,
        }
    ctx_ts = int(st.get("context_updated_at") or 0)
    has_ctx = bool(st.get("context_token"))
    age = max(0, int(time.time()) - ctx_ts) if (has_ctx and ctx_ts > 0) else -1
    return {
        "bound": True,
        "bot_id": str(st.get("ilink_bot_id") or ""),
        "user_id": str(st.get("ilink_user_id") or ""),
        "has_context": has_ctx,
        "context_updated_at": ctx_ts,
        "context_age_sec": age,
        "context_likely_active": bool(has_ctx and age >= 0 and age <= 1500),
        "poller_running": bool(_POLLER_THREAD and _POLLER_THREAD.is_alive()),
        "last_error": _LAST_POLLER_ERROR,
    }


# ===== Official QR Binding Flow =====

def start_qr_login() -> dict:
    url = f"{DEFAULT_BASE_URL}/ilink/bot/get_bot_qrcode?bot_type=3"
    body = _ilink_get(url, timeout=12.0)
    qrcode = str(body.get("qrcode") or "").strip()
    qr_content = str(body.get("qrcode_img_content") or "").strip()
    if not qrcode or not qr_content:
        msg = body.get("errmsg") or body.get("message") or str(body)[:160]
        raise RuntimeError(f"获取微信绑定二维码失败：{msg}")
    data_uri = qr_svg.render_qr_data_uri(qr_content)
    return {
        "ok": True,
        "qrcode": qrcode,
        "qr_url": qr_content,
        "qr_image": data_uri,
        "expires_in": 180,
    }


def poll_qr_login(qrcode: str, store_path: Path | None = None, db_path: Path | None = None) -> dict:
    code_id = str(qrcode or "").strip()
    if not code_id:
        return {"ok": False, "status": "error", "message": "缺少微信二维码标识，请点刷新重试"}
    url = f"{DEFAULT_BASE_URL}/ilink/bot/get_qrcode_status?qrcode={urllib.parse.quote(code_id, safe='')}"
    try:
        # Tencent's get_qrcode_status is a server-side long-poll that holds the connection open
        # until the user scans or the server window expires. A read timeout simply means still waiting.
        body = _ilink_get(url, timeout=8.0)
    except (TimeoutError, OSError) as exc:
        low = str(exc).lower()
        if isinstance(exc, TimeoutError) or "timed out" in low:
            return {"ok": True, "status": "waiting", "message": "请用手机微信扫一扫"}
        return {"ok": False, "status": "network_error", "message": f"暂时连不上微信绑定接口（非二维码过期）：{exc}"}
    except Exception as exc:
        return {"ok": False, "status": "network_error", "message": f"暂时连不上微信绑定接口（非二维码过期）：{exc}"}

    st = str(body.get("status") or "").strip().lower()
    if st in ("wait", "waiting"):
        return {"ok": True, "status": "waiting", "message": "请用手机微信扫一扫"}
    if st in ("scaned", "scanned"):
        return {"ok": True, "status": "scanned", "message": "已扫码，请在微信里点确认绑定"}
    if st == "expired":
        return {"ok": True, "status": "expired", "message": "二维码已过期，请点刷新重新获取"}
    if st != "confirmed":
        return {
            "ok": False,
            "status": "error",
            "message": f"微信接口返回异常状态（{st or 'unknown'}）：{body.get('errmsg') or body.get('message') or '请重试'}",
        }

    bot_token = str(body.get("bot_token") or "").strip()
    if not bot_token:
        return {"ok": False, "status": "error", "message": "微信已确认扫码，但未返回机器人令牌，请刷新重试"}

    state = {
        "bot_token": bot_token,
        "baseurl": _normalize_baseurl(str(body.get("baseurl") or DEFAULT_BASE_URL)),
        "ilink_bot_id": str(body.get("ilink_bot_id") or "").strip(),
        "ilink_user_id": str(body.get("ilink_user_id") or "").strip(),
        "context_token": "",
        "context_updated_at": 0,
        "get_updates_buf": "",
        "saved_at": int(time.time()),
    }
    with _STATE_LOCK:
        save_state(state, store_path=store_path)

    # Auto-register & enable the WeChat iLink notification channel
    try:
        db.init_db(db_path)
        db.upsert_notify_channel(
            "weixin_ilink",
            "weixin_ilink",
            "微信扫码提醒（官方 iLink）",
            True,
            {"bot_id": state["ilink_bot_id"]},
            db_path=db_path,
        )
    except Exception:
        pass

    ensure_poller_running()
    return {
        "ok": True,
        "status": "done",
        "message": "绑定成功！请在微信里给刚绑定的机器人随便发一句「在」，即可激活提醒推送。",
        "weixin": get_status(store_path),
    }


def unbind(store_path: Path | None = None, db_path: Path | None = None) -> dict:
    stop_poller()
    with _STATE_LOCK:
        clear_state(store_path)
    try:
        for ch in db.list_notify_channels(db_path):
            if ch["kind"] == "weixin_ilink":
                db.upsert_notify_channel(ch["id"], ch["kind"], ch["name"], False, {}, db_path=db_path)
    except Exception:
        pass
    return {"ok": True, "weixin": get_status(store_path)}


# ===== Outbound Push =====

def send_text(text: str, *, store_path: Path | None = None, to_user_id: str = "", context_token: str = "") -> dict:
    with _STATE_LOCK:
        st = load_state(store_path)
    if not st or not st.get("bot_token"):
        raise ValueError("尚未绑定微信提醒，请先点「微信扫码绑定」完成授权")
    uid = str(to_user_id or st.get("ilink_user_id") or "").strip()
    ctx = str(context_token or st.get("context_token") or "").strip()
    if not uid or not ctx:
        raise ValueError(
            "尚未收到你在微信里发给机器人的首条消息：请打开微信找到刚绑定的机器人，随便发一句「在」激活通道后再测试。"
        )
    baseurl = _normalize_baseurl(str(st.get("baseurl") or DEFAULT_BASE_URL))
    payload = {
        "msg": {
            "from_user_id": "",
            "to_user_id": uid,
            "client_id": f"perch-{uuid.uuid4().hex}",
            "message_type": 2,
            "message_state": 2,
            "context_token": ctx,
            "item_list": [
                {
                    "type": 1,
                    "text_item": {"text": str(text or "")[:3500]},
                }
            ],
        },
        "base_info": {"channel_version": CHANNEL_VERSION},
    }
    try:
        resp = _ilink_post(
            f"{baseurl}/ilink/bot/sendmessage",
            payload,
            bot_token=str(st["bot_token"]),
            timeout=15.0,
        )
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(300).decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(
            f"微信 iLink 拒绝了本次推送（HTTP {exc.code}，可能是对话上下文已超过 20–30 分钟失效）。请打开微信给机器人随便发一句话重新激活。{body[:120]}"
        ) from exc

    ret = resp.get("ret")
    errcode = resp.get("errcode")
    if (ret is not None and int(ret) != 0) or (errcode is not None and int(errcode) != 0):
        code = errcode if (errcode is not None and int(errcode) != 0) else ret
        errmsg = str(resp.get("errmsg") or resp.get("message") or "")
        raise RuntimeError(
            f"微信推送未送达（code={code}）：微信官方主动推送令牌可能已静默超时失效（约 20–30 分钟）。请打开微信给机器人发任意一句话即可恢复，重要提醒建议同时开邮箱或 QQ 兜底。{errmsg[:120]}"
        )
    return {"ok": True, "detail": "已通过微信官方 iLink 送达"}


# ===== Inbound Long-Poll Thread (Auto-refreshes context_token & answers "状态") =====

def _build_quick_status_reply() -> str:
    try:
        targets = db.list_targets_with_counts()
        watching = [t for t in targets if t.get("status") == "watching"]
        vid_unread = sum(int(t.get("unread_count") or 0) for t in targets)
        pm_rules = db.list_pm_rules_with_counts()
        pm_unread = sum(int(r.get("unread_count") or 0) for r in pm_rules)
        lines = [
            "【Perch 当前状态】",
            f"· 正在蹲守视频/动态：{len(watching)} 条（未读更新 {vid_unread} 条）",
            f"· 私信规则：{sum(1 for r in pm_rules if r.get('enabled'))} 条启用中（未读私信 {pm_unread} 条）",
        ]
        hot_v = [t for t in targets if int(t.get("unread_count") or 0) > 0][:3]
        if hot_v:
            lines.append("最新视频未读：")
            for t in hot_v:
                lines.append(f"  - 《{str(t.get('title') or '')[:22]}》({t['unread_count']}条)")
        hot_p = [r for r in pm_rules if int(r.get("unread_count") or 0) > 0][:3]
        if hot_p:
            lines.append("最新私信未读：")
            for r in hot_p:
                lines.append(f"  - {r['name']}（{r['unread_count']}条）")
        lines.append("微信推送通道已刷新激活。")
        return "\n".join(lines)
    except Exception:
        return "Perch 微信提醒通道已刷新激活。"


def _extract_inbound_text(msg: dict) -> str:
    parts = []
    for item in (msg.get("item_list") or []):
        if int(item.get("type") or 0) == 1:
            t = str(((item.get("text_item") or {}).get("text")) or "").strip()
            if t:
                parts.append(t)
    return " ".join(parts).strip()


def _poller_loop() -> None:
    global _LAST_POLLER_ERROR
    while not _POLLER_STOP.is_set():
        with _STATE_LOCK:
            st = load_state()
        if not st or not st.get("bot_token"):
            if _POLLER_STOP.wait(5.0):
                break
            continue

        baseurl = _normalize_baseurl(str(st.get("baseurl") or DEFAULT_BASE_URL))
        buf = str(st.get("get_updates_buf") or "")
        try:
            resp = _ilink_post(
                f"{baseurl}/ilink/bot/getupdates",
                {
                    "get_updates_buf": buf,
                    "base_info": {"channel_version": CHANNEL_VERSION},
                },
                bot_token=str(st["bot_token"]),
                timeout=38.0,
            )
            _LAST_POLLER_ERROR = ""
            new_buf = str(resp.get("get_updates_buf") or buf)
            msgs = resp.get("msgs") or []
            changed = new_buf != buf
            reply_targets: list[tuple[str, str, str]] = []
            for m in msgs:
                if int(m.get("message_type") or 0) == 2:
                    continue  # ignore bot echo
                from_uid = str(m.get("from_user_id") or "").strip()
                ctx = str(m.get("context_token") or "").strip()
                if from_uid and ctx:
                    st["ilink_user_id"] = from_uid
                    st["context_token"] = ctx
                    st["context_updated_at"] = int(time.time())
                    changed = True
                    reply_targets.append((from_uid, ctx, _extract_inbound_text(m)))
            if changed:
                st["get_updates_buf"] = new_buf
                with _STATE_LOCK:
                    save_state(st)
            for uid, ctx, utext in reply_targets:
                try:
                    if any(k in utext.lower() for k in ("状态", "未读", "查", "status", "ping")):
                        reply = _build_quick_status_reply()
                    else:
                        reply = "已收到，Perch 微信提醒通道已激活。接下来约 20–30 分钟内有新动静会直接推到这里（发「状态」可随时查未读汇总）。"
                    send_text(reply, to_user_id=uid, context_token=ctx)
                except Exception:
                    pass
        except Exception as exc:
            _LAST_POLLER_ERROR = str(exc)[:200]
            if _POLLER_STOP.wait(6.0):
                break


def ensure_poller_running() -> None:
    global _POLLER_THREAD
    if not load_state():
        return
    if _POLLER_THREAD and _POLLER_THREAD.is_alive():
        return
    _POLLER_STOP.clear()
    _POLLER_THREAD = threading.Thread(target=_poller_loop, name="perch-weixin-ilink", daemon=True)
    _POLLER_THREAD.start()


def stop_poller() -> None:
    _POLLER_STOP.set()
    if _POLLER_THREAD and _POLLER_THREAD.is_alive():
        _POLLER_THREAD.join(timeout=1.5)
