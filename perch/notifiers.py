"""BYOC multi-channel notification bus (100% pure Python stdlib, zero author relay server).

Supported channel kinds:
- desktop_toast : Native Windows Tray Host notification queue (enabled by default, zero config)
- smtp_email    : QQ Mail / 163 / Gmail / Custom SMTP SSL or STARTTLS
- wecom         : Enterprise WeChat group robot webhook
- feishu        : Feishu / Lark group robot webhook (with optional HMAC secret)
- dingtalk      : DingTalk group robot webhook (with optional HMAC secret)
- bark          : iOS Bark APNs push URL
- ntfy          : ntfy topic URL (+ optional Bearer token)
- serverchan    : ServerChan Turbo SendKey
- wxpusher      : WxPusher AppToken + UID
- pushplus      : PushPlus Token
- onebot_v11    : Standard OneBot v11 HTTP API (private QQ or QQ group, self-hosted NapCat/LLOneBot)
- telegram      : Telegram Bot API
- discord       : Discord Webhook
- webhook       : Generic JSON POST Webhook

Also provides local RSS 2.0 XML generation (/rss.xml).
"""

from __future__ import annotations

import base64
from collections import deque
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formatdate
import hashlib
import hmac
import html
import json
import os
from pathlib import Path
import smtplib
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape as xml_escape

from perch import clues, db, weixin_ilink

CHANNEL_LABELS = {
    "pinned_added": "新增置顶",
    "pinned_changed": "置顶更新",
    "pinned_removed": "置顶变动",
    "desc_changed": "简介修改",
    "pages_added": "新增分 P",
    "season_added": "合集更新",
    "up_comment": "UP 新评论",
    "up_subreply": "UP 回复",
    "up_dynamic": "UP 新动态",
    "community_clue": "评论区链接",
}

SMTP_PRESETS = {
    "qq": {"host": "smtp.qq.com", "port": 465, "ssl": True, "label": "QQ 邮箱"},
    "163": {"host": "smtp.163.com", "port": 465, "ssl": True, "label": "网易 163 邮箱"},
    "gmail": {"host": "smtp.gmail.com", "port": 465, "ssl": True, "label": "Gmail"},
    "custom": {"host": "", "port": 465, "ssl": True, "label": "自定义邮箱"},
}

CHANNEL_CATALOG = [
    {
        "kind": "desktop_toast",
        "name": "电脑桌面弹窗",
        "group": "desktop",
        "desc": "无需配置，蹲到更新直接在桌面右下角提醒，点击直达",
    },
    {
        "kind": "smtp_email",
        "name": "邮箱提醒（推荐 QQ 邮箱）",
        "group": "mobile",
        "desc": "发到自己的邮箱；微信或手机 QQ 开启邮箱提醒即可秒收，长期稳定不失效",
    },
    {
        "kind": "weixin_ilink",
        "name": "微信扫码提醒（官方 iLink）",
        "group": "mobile",
        "desc": "微信官方机器人扫码直连，无需第三方中转（注：静默超 20–30 分钟需在微信发一句重新激活，跨天建议配合邮箱或 QQ 兜底）",
    },
    {
        "kind": "wecom",
        "name": "企业微信群机器人",
        "group": "mobile",
        "desc": "粘贴群机器人 Webhook 链接即可推送",
    },
    {
        "kind": "feishu",
        "name": "飞书群机器人",
        "group": "mobile",
        "desc": "粘贴飞书自定义机器人 Webhook（可选签名密钥）",
    },
    {
        "kind": "dingtalk",
        "name": "钉钉群机器人",
        "group": "mobile",
        "desc": "粘贴钉钉自定义机器人 Webhook（可选加签密钥）",
    },
    {
        "kind": "serverchan",
        "name": "Server酱（微信推送）",
        "group": "mobile",
        "desc": "填入 SendKey 即可直接推送到微信",
    },
    {
        "kind": "wxpusher",
        "name": "WxPusher（微信推送）",
        "group": "mobile",
        "desc": "填入 AppToken 与 UID 推送微信图文消息",
    },
    {
        "kind": "pushplus",
        "name": "PushPlus（微信推送）",
        "group": "mobile",
        "desc": "填入 Token 推送到微信",
    },
    {
        "kind": "bark",
        "name": "Bark（iPhone 推送）",
        "group": "mobile",
        "desc": "粘贴 Bark 推送地址，走苹果官方推送",
    },
    {
        "kind": "ntfy",
        "name": "ntfy（跨平台推送）",
        "group": "mobile",
        "desc": "填入 ntfy 主题地址（支持自建或公共服）",
    },
    {
        "kind": "onebot_v11",
        "name": "OneBot v11 机器人（NapCat / Lagrange / LLBot）",
        "group": "advanced",
        "desc": "通用 OneBot v11 协议，兼容 NapCat、Lagrange.OneBot、LLBot、go-cqhttp（支持 HTTP 与 WebSocket）",
    },
    {
        "kind": "satori",
        "name": "Satori 协议机器人（Koishi / Chronocat / LLBot）",
        "group": "advanced",
        "desc": "现代跨平台 Satori 标准接口（POST /v1/message.create），适配 Koishi、Chronocat 等",
    },
    {
        "kind": "milky",
        "name": "Milky 协议机器人（Lagrange.Milky / LLBot）",
        "group": "advanced",
        "desc": "新一代 Milky HTTP 接口，适配 Lagrange.Milky、LLBot Milky 等协议端",
    },
    {
        "kind": "qq_official",
        "name": "QQ 官方机器人（开放平台 OpenAPI v2）",
        "group": "advanced",
        "desc": "腾讯官方合规接口（需 AppID + ClientSecret），支持单聊、群聊或频道推送",
    },
    {
        "kind": "telegram",
        "name": "Telegram Bot",
        "group": "advanced",
        "desc": "填入 Bot Token 与 Chat ID",
    },
    {
        "kind": "discord",
        "name": "Discord Webhook",
        "group": "advanced",
        "desc": "粘贴频道 Webhook 地址",
    },
    {
        "kind": "webhook",
        "name": "自定义 Webhook",
        "group": "advanced",
        "desc": "向任意接口 POST 标准 JSON 更新摘要",
    },
]

# In-memory event queue consumed by Windows Tray Host (/api/host/events)
_HOST_EVENT_LOCK = threading.Lock()
_HOST_EVENTS: deque[dict] = deque(maxlen=60)
# App cards get their own budget (one visible stack). Bursts can replace only
# other app cards. Durable records and unread counts live in SQLite.
_HOST_APP_EVENTS: deque[dict] = deque(maxlen=3)
_HOST_EVENT_SEQ = 0


def push_host_toast_event(
    title: str,
    body: str,
    *,
    target_key: str = "",
    pm_rule_id: str = "",
    app_source_id: str = "",
    jump_url: str = "",
    category: str = "video",
    badge_text: str = "",
    avatar_url: str = "",
    tags: list[str] | None = None,
    force_bypass_dnd: bool = False,
    db_path: Path | None = None,
) -> dict | None:
    global _HOST_EVENT_SEQ
    try:
        settings = db.get_settings(db_path)
    except Exception:
        settings = dict(db.DEFAULT_SETTINGS)
    if not force_bypass_dnd and settings.get("desktop_dnd"):
        return None
    with _HOST_EVENT_LOCK:
        _HOST_EVENT_SEQ += 1
        ev = {
            "seq": _HOST_EVENT_SEQ,
            "kind": "toast",
            "category": str(category or "video"),
            "badge_text": str(badge_text or ("私信提醒" if category == "pm" else "应用提醒" if category == "app" else "测试提醒" if category == "test" else "蹲更提醒")),
            "title": str(title or "Perch · 蹲到新更新")[:80],
            "body": str(body or "")[:240],
            "avatar_url": str(avatar_url or ""),
            "tags": [str(t)[:28] for t in (tags or [])[:3]],
            "target_key": str(target_key or ""),
            "pm_rule_id": str(pm_rule_id or ""),
            "app_source_id": str(app_source_id or ""),
            "jump_url": str(jump_url or ""),
            "sound": bool(settings.get("desktop_sound", True)),
            "duration_sec": max(4, min(20, int(settings.get("desktop_card_duration_sec") or 8))),
            "theme": str(settings.get("theme") or "light"),
            "ts": db.now_ts(),
        }
        if ev["category"] == "app":
            if force_bypass_dnd:
                ev["bypass_dnd"] = True
            _HOST_APP_EVENTS.append(ev)
        else:
            _HOST_EVENTS.append(ev)
        return ev


def pop_host_events_since(after_seq: int = 0) -> tuple[list[dict], int]:
    with _HOST_EVENT_LOCK:
        # One cursor across both queues. Never advance it past a concurrent push.
        after = int(after_seq)
        items = [e for e in _HOST_EVENTS if e["seq"] > after]
        if _HOST_APP_EVENTS and _HOST_APP_EVENTS[-1]["seq"] > after:
            items.extend(e for e in _HOST_APP_EVENTS if e["seq"] > after)
            items.sort(key=lambda e: e["seq"])
        return items, _HOST_EVENT_SEQ


# ===== Digest Formatting =====

def format_digest(signals: list[dict], targets_map: dict[str, dict]) -> dict:
    if not signals:
        return {"title": "", "text": "", "markdown": "", "html": "", "first_target_key": "", "first_jump_url": ""}

    shown = signals[:6]
    first = shown[0]
    first_tk = str(first.get("target_key") or "")
    first_t = targets_map.get(first_tk) or {}
    first_url = str(first.get("jump_url") or first_t.get("jump_url") or "")

    title = (
        "Perch · 蹲到 1 条新更新"
        if len(signals) == 1
        else f"Perch · 蹲到 {len(signals)} 条新更新"
    )

    text_lines = [title]
    md_lines = [f"### {title}", ""]
    html_items: list[str] = []

    for idx, sig in enumerate(shown, start=1):
        tk = str(sig.get("target_key") or "")
        t = targets_map.get(tk) or {}
        ttitle = str(t.get("title") or tk).strip()
        short_title = (ttitle[:30] + "…") if len(ttitle) > 31 else ttitle
        ch_label = CHANNEL_LABELS.get(sig.get("channel", ""), "新更新")
        prefix = f"{idx}. " if len(shown) > 1 else ""

        content = str(sig.get("content") or "").replace("\n", " ").strip()
        if len(content) > 160:
            content = content[:159] + "…"

        res_items = clues.flatten_resource_items(sig.get("clues") or {})
        res_brief = " / ".join(f"{it['label']}: {it['value']}" for it in res_items[:2])
        link = str(sig.get("jump_url") or t.get("jump_url") or "")

        text_lines.append(f"{prefix}《{short_title}》· {ch_label}")
        if content:
            text_lines.append(f"   {content}")
        if res_brief:
            text_lines.append(f"   链接：{res_brief}")
        if link:
            text_lines.append(f"   直达：{link}")

        md_lines.append(f"**{prefix}《{short_title}》· {ch_label}**")
        if content:
            md_lines.append(f"> {content}")
        if res_brief:
            md_lines.append(f"- 线索：`{res_brief}`")
        if link:
            md_lines.append(f"- [点击打开原页]({link})")
        md_lines.append("")

        html_parts = [
            f"<div style='margin:0 0 14px;padding:12px 14px;border:1px solid #e7e1d7;border-radius:10px;background:#fff;'>",
            f"<div style='font-weight:600;color:#1f1d1a;margin-bottom:6px;'>{html.escape(prefix)}《{html.escape(short_title)}》 · <span style='color:#c84637;'>{html.escape(ch_label)}</span></div>",
        ]
        if content:
            html_parts.append(f"<div style='color:#44403c;font-size:14px;line-height:1.6;margin-bottom:6px;'>{html.escape(content)}</div>")
        if res_brief:
            html_parts.append(f"<div style='color:#0f5c4d;font-size:13px;margin-bottom:6px;'>线索：{html.escape(res_brief)}</div>")
        if link:
            html_parts.append(f"<div><a href='{html.escape(link)}' style='color:#c84637;text-decoration:none;font-size:13px;'>点击直达 B 站查看 →</a></div>")
        html_parts.append("</div>")
        html_items.append("".join(html_parts))

    if len(signals) > len(shown):
        extra = f"另有 {len(signals) - len(shown)} 条更新，可在 Perch 桌面端查看完整列表。"
        text_lines.append(extra)
        md_lines.append(extra)
        html_items.append(f"<p style='color:#78716c;font-size:12px;'>{html.escape(extra)}</p>")

    html_doc = (
        "<div style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Microsoft YaHei,sans-serif;"
        "max-width:600px;margin:0 auto;padding:16px;background:#f8f5ef;border-radius:12px;'>"
        f"<h2 style='margin:0 0 14px;font-size:18px;color:#1f1d1a;'>{html.escape(title)}</h2>"
        + "".join(html_items)
        + "</div>"
    )

    first_summary = f"《{str(first_t.get('title') or first_tk)[:26]}》· {CHANNEL_LABELS.get(first.get('channel', ''), '新更新')}"
    first_content = str(first.get("content") or "").replace("\n", " ").strip()[:120]
    toast_body = f"{first_summary}\n{first_content}" if first_content else first_summary
    if len(signals) > 1:
        toast_body = f"{first_summary} 等共 {len(signals)} 条新动静"

    return {
        "title": title,
        "toast_body": toast_body,
        "text": "\n".join(text_lines),
        "markdown": "\n".join(md_lines),
        "html": html_doc,
        "first_target_key": first_tk,
        "first_jump_url": first_url,
        "avatar_url": str(first_t.get("cover_url") or ""),
        "category": "video",
        "badge_text": CHANNEL_LABELS.get(first.get("channel", ""), "蹲更提醒"),
        "tags": [str(first_t.get("author") or "")] if first_t.get("author") else [],
        "count": len(signals),
    }


def format_pm_digest(pm_msgs: list[dict], rules_map: dict[str, dict]) -> dict:
    if not pm_msgs:
        return {"title": "", "text": "", "markdown": "", "html": "", "first_target_key": "", "first_jump_url": "", "pm_rule_id": ""}

    shown = pm_msgs[:6]
    first = shown[0]
    first_rule = rules_map.get(str(first.get("rule_id") or "")) or {}
    first_url = str(first.get("jump_url") or f"https://message.bilibili.com/#/whisper/mid{first.get('talker_id') or ''}")
    sender_name = str(first.get("sender_name") or f"UID {first.get('sender_uid') or ''}")

    title = (
        f"私信 · {sender_name}"
        if len(pm_msgs) == 1
        else f"Perch · 蹲到 {len(pm_msgs)} 条目标私信"
    )

    text_lines = [title]
    md_lines = [f"### {title}", ""]
    html_items: list[str] = []

    for idx, m in enumerate(shown, start=1):
        rule = rules_map.get(str(m.get("rule_id") or "")) or {}
        rname = str(rule.get("name") or "私信规则")
        sname = str(m.get("sender_name") or f"UID {m.get('sender_uid') or ''}")
        reasons = m.get("matched_reasons") or []
        reason_str = " · ".join(str(x) for x in reasons[:3])
        prefix = f"{idx}. " if len(shown) > 1 else ""
        content = str(m.get("content") or "").replace("\n", " ").strip()
        if len(content) > 180:
            content = content[:179] + "…"
        link = str(m.get("jump_url") or f"https://message.bilibili.com/#/whisper/mid{m.get('talker_id') or ''}")

        text_lines.append(f"{prefix}{sname}（命中：{rname}{' · ' + reason_str if reason_str else ''}）")
        if content:
            text_lines.append(f"   {content}")
        text_lines.append(f"   直达私信：{link}")

        md_lines.append(f"**{prefix}{sname}** · {rname}")
        if reason_str:
            md_lines.append(f"- 命中原因：{reason_str}")
        if content:
            md_lines.append(f"> {content}")
        md_lines.append(f"- [打开 B 站私信回复]({link})")
        md_lines.append("")

        html_items.append(
            "<div style='margin:0 0 12px;padding:12px 14px;border:1px solid #e7e1d7;border-radius:10px;background:#fff;'>"
            f"<div style='font-weight:600;color:#1f1d1a;margin-bottom:4px;'>{html.escape(prefix)}{html.escape(sname)} <span style='color:#c84637;font-size:12px;'>· {html.escape(rname)}</span></div>"
            + (f"<div style='color:#78716c;font-size:12px;margin-bottom:6px;'>{html.escape(reason_str)}</div>" if reason_str else "")
            + (f"<div style='color:#44403c;font-size:14px;line-height:1.6;margin-bottom:6px;'>{html.escape(content)}</div>" if content else "")
            + f"<div><a href='{html.escape(link)}' style='color:#c84637;text-decoration:none;font-size:13px;'>点击去 B 站回复 →</a></div>"
            "</div>"
        )

    html_doc = (
        "<div style='font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Microsoft YaHei,sans-serif;"
        "max-width:600px;margin:0 auto;padding:16px;background:#f8f5ef;border-radius:12px;'>"
        f"<h2 style='margin:0 0 14px;font-size:18px;color:#1f1d1a;'>{html.escape(title)}</h2>"
        + "".join(html_items)
        + "</div>"
    )

    first_content = str(first.get("content") or "").replace("\n", " ").strip()[:120]
    toast_body = first_content or f"命中规则「{first_rule.get('name') or '私信'}」"
    if len(pm_msgs) > 1:
        toast_body = f"{sender_name}：{first_content[:60]} 等共 {len(pm_msgs)} 条私信"

    return {
        "title": title,
        "toast_body": toast_body,
        "text": "\n".join(text_lines),
        "markdown": "\n".join(md_lines),
        "html": html_doc,
        "first_target_key": "",
        "pm_rule_id": str(first.get("rule_id") or ""),
        "first_jump_url": first_url,
        "avatar_url": str(first.get("sender_face") or ""),
        "category": "pm",
        "badge_text": str(first_rule.get("name") or "私信提醒")[:18],
        "tags": list(first.get("matched_reasons") or [])[:3],
        "count": len(pm_msgs),
    }


# ===== HTTP helper =====

def humanize_error(exc: Exception, target_hint: str = "") -> str:
    """Turn raw socket/HTTP/SMTP exceptions into clear, actionable Chinese messages with root cause."""
    raw = str(exc).strip()
    low = raw.lower()
    where = f"（{target_hint}）" if target_hint else ""

    if isinstance(exc, ValueError):
        return raw

    if isinstance(exc, smtplib.SMTPAuthenticationError) or "535" in raw:
        return f"邮箱账号或授权码验证失败：请确认填的是「SMTP 授权码」而非邮箱登录密码，且已开启 SMTP 服务。（{raw[:140]}）"

    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        detail = ""
        try:
            detail = exc.read(400).decode("utf-8", errors="replace").strip()
        except Exception:
            pass
        if code in (401, 403):
            return f"身份认证未通过（HTTP {code}），请检查 Token、密钥或白名单配置是否正确。{('返回：' + detail[:120]) if detail else ''}"
        if code == 404:
            return f"接口地址不存在（HTTP 404）{where}，请核对地址路径或所选协议类型是否正确。"
        if code == 429:
            return f"对方接口触发频率限制（HTTP 429），请稍后再试。"
        return f"对方接口返回 HTTP {code}{where}。{('返回：' + detail[:140]) if detail else ''}"

    if isinstance(exc, ConnectionRefusedError) or "10061" in raw or "connection refused" in low:
        return f"连不上目标服务{where}：服务未启动、地址或端口填错。请先确认对应的机器人或推送服务已打开。（原始错误：{raw[:120]}）"

    if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in low:
        return f"连接超时{where}：对方在限定时间内没有响应，请检查网络、防火墙或服务是否正常运行。（原始错误：{raw[:120]}）"

    if isinstance(exc, socket.gaierror) or "getaddrinfo failed" in low:
        return f"找不到服务器域名{where}：请检查网址拼写或当前网络连接。（原始错误：{raw[:120]}）"

    if isinstance(exc, ssl.SSLError) or "ssl" in low and "cert" in low:
        return f"安全连接（SSL/TLS）校验失败{where}：请检查端口与 SSL 开关是否匹配。（原始错误：{raw[:120]}）"

    return raw or "发送失败（未知原因）"


def _post_json(
    url: str,
    payload: dict,
    headers: dict[str, str] | None = None,
    timeout: float = 12.0,
    bypass_proxy: bool = False,
) -> tuple[int, str]:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    hdrs = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "Perch/2.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=raw, headers=hdrs, method="POST")
    if bypass_proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.read(200_000).decode("utf-8", errors="replace")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read(200_000).decode("utf-8", errors="replace")


def _is_loopback_url(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host in ("127.0.0.1", "localhost", "::1")


# ===== Individual Channel Senders =====

def _send_desktop_toast(cfg: dict, digest: dict) -> dict:
    ev = push_host_toast_event(
        digest["title"],
        digest["toast_body"],
        target_key=str(digest.get("first_target_key") or ""),
        pm_rule_id=str(digest.get("pm_rule_id") or ""),
        jump_url=str(digest.get("first_jump_url") or ""),
        category=str(digest.get("category") or "video"),
        badge_text=str(digest.get("badge_text") or ""),
        avatar_url=str(digest.get("avatar_url") or ""),
        tags=list(digest.get("tags") or []),
        force_bypass_dnd=bool(digest.get("is_test")),
        db_path=digest.get("_db_path"),
    )
    if ev is None:
        return {"ok": True, "detail": "桌面弹窗当前处于免打扰，已静默记录"}
    return {"ok": True, "detail": "已送达桌面悬浮卡片队列"}


def _send_weixin_ilink(cfg: dict, digest: dict) -> dict:
    return weixin_ilink.send_text(digest["text"])


def _send_smtp_email(cfg: dict, digest: dict) -> dict:
    preset = SMTP_PRESETS.get(str(cfg.get("preset") or "qq")) or SMTP_PRESETS["custom"]
    host = str(cfg.get("host") or preset["host"]).strip()
    port = int(cfg.get("port") or preset["port"] or 465)
    use_ssl = bool(cfg.get("ssl", preset["ssl"]))
    username = str(cfg.get("username") or "").strip()
    password = str(cfg.get("password") or "").strip()
    to_addr = str(cfg.get("to_email") or username).strip()

    if not host or not username or not password or not to_addr:
        raise ValueError("邮箱配置不完整（需填写发件邮箱、授权码与收件邮箱）")

    msg = MIMEMultipart("alternative")
    msg["From"] = f"Perch <{username}>"
    msg["To"] = to_addr
    msg["Date"] = formatdate(localtime=True)
    msg["Subject"] = Header(digest["title"], "utf-8")
    msg.attach(MIMEText(digest["text"], "plain", "utf-8"))
    msg.attach(MIMEText(digest["html"], "html", "utf-8"))

    ctx = ssl.create_default_context()
    if use_ssl:
        with smtplib.SMTP_SSL(host, port, timeout=15, context=ctx) as server:
            server.login(username, password)
            server.sendmail(username, [to_addr], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.ehlo()
            server.starttls(context=ctx)
            server.login(username, password)
            server.sendmail(username, [to_addr], msg.as_string())
    return {"ok": True, "detail": f"已发邮件至 {to_addr}"}


def _send_wecom(cfg: dict, digest: dict) -> dict:
    url = str(cfg.get("webhook_url") or "").strip()
    if not url:
        raise ValueError("请填写企业微信群机器人 Webhook 地址")
    _, body = _post_json(url, {"msgtype": "markdown", "markdown": {"content": digest["markdown"][:3800]}})
    data = json.loads(body)
    if data.get("errcode") != 0:
        raise RuntimeError(f"企业微信返回错误：{data.get('errmsg') or data.get('errcode')}")
    return {"ok": True, "detail": "已发送企业微信"}


def _send_feishu(cfg: dict, digest: dict) -> dict:
    url = str(cfg.get("webhook_url") or "").strip()
    secret = str(cfg.get("secret") or "").strip()
    if not url:
        raise ValueError("请填写飞书群机器人 Webhook 地址")
    payload: dict = {"msg_type": "text", "content": {"text": digest["text"]}}
    if secret:
        ts = str(int(time.time()))
        string_to_sign = f"{ts}\n{secret}".encode("utf-8")
        hmac_code = hmac.new(string_to_sign, digestmod=hashlib.sha256).digest()
        payload["timestamp"] = ts
        payload["sign"] = base64.b64encode(hmac_code).decode("ascii")
    _, body = _post_json(url, payload)
    data = json.loads(body)
    if data.get("code", 0) != 0 and data.get("StatusCode", 0) != 0:
        raise RuntimeError(f"飞书返回错误：{data.get('msg') or body[:160]}")
    return {"ok": True, "detail": "已发送飞书"}


def _send_dingtalk(cfg: dict, digest: dict) -> dict:
    url = str(cfg.get("webhook_url") or "").strip()
    secret = str(cfg.get("secret") or "").strip()
    if not url:
        raise ValueError("请填写钉钉群机器人 Webhook 地址")
    if secret:
        ts = str(int(time.time() * 1000))
        sign_str = f"{ts}\n{secret}".encode("utf-8")
        sign = urllib.parse.quote_plus(
            base64.b64encode(hmac.new(secret.encode("utf-8"), sign_str, digestmod=hashlib.sha256).digest())
        )
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={ts}&sign={sign}"
    _, body = _post_json(
        url,
        {"msgtype": "markdown", "markdown": {"title": digest["title"], "text": digest["markdown"][:4000]}},
    )
    data = json.loads(body)
    if data.get("errcode", 0) != 0:
        raise RuntimeError(f"钉钉返回错误：{data.get('errmsg') or data.get('errcode')}")
    return {"ok": True, "detail": "已发送钉钉"}


def _send_bark(cfg: dict, digest: dict) -> dict:
    base_url = str(cfg.get("url") or "").strip().rstrip("/")
    if not base_url:
        raise ValueError("请填写 Bark 推送地址")
    payload = {
        "title": digest["title"],
        "body": digest["text"][:1000],
        "group": "Perch",
    }
    if digest.get("first_jump_url"):
        payload["url"] = digest["first_jump_url"]
    _, body = _post_json(base_url, payload)
    data = json.loads(body)
    if data.get("code") not in (200, 0, None):
        raise RuntimeError(f"Bark 返回错误：{data.get('message') or body[:160]}")
    return {"ok": True, "detail": "已发送 Bark"}


def _send_ntfy(cfg: dict, digest: dict) -> dict:
    topic_url = str(cfg.get("url") or "").strip()
    token = str(cfg.get("token") or "").strip()
    if not topic_url:
        raise ValueError("请填写 ntfy 主题地址（如 https://ntfy.sh/你的随机主题）")
    hdrs = {
        "Title": digest["title"].encode("utf-8").decode("latin-1", errors="ignore") or "Perch",
        "Content-Type": "text/plain; charset=utf-8",
    }
    if digest.get("first_jump_url"):
        hdrs["Click"] = digest["first_jump_url"]
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(topic_url, data=digest["text"].encode("utf-8"), headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=12.0) as resp:
        resp.read(4096)
    return {"ok": True, "detail": "已发送 ntfy"}


def _send_serverchan(cfg: dict, digest: dict) -> dict:
    key = str(cfg.get("sendkey") or "").strip()
    if not key:
        raise ValueError("请填写 Server酱 SendKey")
    url = f"https://sctapi.ftqq.com/{urllib.parse.quote(key)}.send"
    _, body = _post_json(url, {"title": digest["title"], "desp": digest["markdown"]})
    data = json.loads(body)
    if data.get("code") != 0:
        raise RuntimeError(f"Server酱返回错误：{data.get('message') or body[:160]}")
    return {"ok": True, "detail": "已发送 Server酱"}


def _send_wxpusher(cfg: dict, digest: dict) -> dict:
    app_token = str(cfg.get("app_token") or "").strip()
    uid = str(cfg.get("uid") or "").strip()
    if not app_token or not uid:
        raise ValueError("请填写 WxPusher 的 AppToken 和 UID")
    payload = {
        "appToken": app_token,
        "content": digest["html"],
        "summary": digest["title"],
        "contentType": 2,
        "uids": [u.strip() for u in uid.split(",") if u.strip()],
    }
    if digest.get("first_jump_url"):
        payload["url"] = digest["first_jump_url"]
    _, body = _post_json("https://wxpusher.zjiecode.com/api/send/message", payload)
    data = json.loads(body)
    if data.get("code") != 1000:
        raise RuntimeError(f"WxPusher 返回错误：{data.get('msg') or body[:160]}")
    return {"ok": True, "detail": "已发送 WxPusher"}


def _send_pushplus(cfg: dict, digest: dict) -> dict:
    token = str(cfg.get("token") or "").strip()
    if not token:
        raise ValueError("请填写 PushPlus Token")
    _, body = _post_json(
        "https://www.pushplus.plus/send",
        {"token": token, "title": digest["title"], "content": digest["html"], "template": "html"},
    )
    data = json.loads(body)
    if data.get("code") != 200:
        raise RuntimeError(f"PushPlus 返回错误：{data.get('msg') or body[:160]}")
    return {"ok": True, "detail": "已发送 PushPlus"}


def _ws_send_onebot_action(ws_url: str, action: str, params: dict, token: str = "", timeout: float = 12.0) -> dict:
    """Minimal zero-dependency RFC 6455 WebSocket client for OneBot v11 ws:// and wss:// servers."""
    parsed = urllib.parse.urlsplit(ws_url)
    is_tls = parsed.scheme.lower() == "wss"
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if is_tls else 80)
    path = parsed.path or "/"
    q_parts = [parsed.query] if parsed.query else []
    if token and "access_token=" not in (parsed.query or ""):
        q_parts.append(f"access_token={urllib.parse.quote(token, safe='')}")
    if q_parts:
        path = f"{path}?{'&'.join(q_parts)}"

    raw_sock = socket.create_connection((host, port), timeout=timeout)
    sock = ssl.create_default_context().wrap_socket(raw_sock, server_hostname=host) if is_tls else raw_sock
    sock.settimeout(timeout)
    try:
        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        req_lines = [
            f"GET {path} HTTP/1.1",
            f"Host: {host}:{port}",
            "Upgrade: websocket",
            "Connection: Upgrade",
            f"Sec-WebSocket-Key: {ws_key}",
            "Sec-WebSocket-Version: 13",
        ]
        if token:
            req_lines.append(f"Authorization: Bearer {token}")
        req_lines.append("\r\n")
        sock.sendall("\r\n".join(req_lines).encode("utf-8"))

        # Read HTTP 101 handshake headers
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("OneBot WebSocket 握手意外断开")
            buf += chunk
            if len(buf) > 32768:
                raise RuntimeError("OneBot WebSocket 握手响应过大")
        hdr_raw, leftover = buf.split(b"\r\n\r\n", 1)
        status_line = hdr_raw.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
        if "101" not in status_line:
            raise RuntimeError(f"OneBot WebSocket 握手失败：{status_line}")

        echo_id = f"perch_{int(time.time() * 1000)}_{os.urandom(3).hex()}"
        frame_payload = json.dumps({"action": action, "params": params, "echo": echo_id}, ensure_ascii=False).encode("utf-8")
        mask = os.urandom(4)
        plen = len(frame_payload)
        header = bytearray([0x81])  # FIN + text frame
        if plen < 126:
            header.append(0x80 | plen)
        elif plen < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", plen))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", plen))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(frame_payload))
        sock.sendall(bytes(header) + mask + masked)

        # Read frames until matching echo arrives
        rbuf = bytearray(leftover)

        def recv_exact(n: int) -> bytes:
            while len(rbuf) < n:
                ch = sock.recv(4096)
                if not ch:
                    raise RuntimeError("OneBot WebSocket 读取响应时断开")
                rbuf.extend(ch)
            out = bytes(rbuf[:n])
            del rbuf[:n]
            return out

        deadline = time.time() + timeout
        while time.time() < deadline:
            b1, b2 = recv_exact(2)
            opcode = b1 & 0x0F
            is_masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", recv_exact(8))[0]
            mkey = recv_exact(4) if is_masked else b""
            data_bytes = recv_exact(length)
            if is_masked:
                data_bytes = bytes(b ^ mkey[i % 4] for i, b in enumerate(data_bytes))
            if opcode == 0x8:  # close
                break
            if opcode == 0x9:  # ping -> pong
                sock.sendall(b"\x8a\x80" + os.urandom(4))
                continue
            if opcode == 0x1:
                try:
                    msg = json.loads(data_bytes.decode("utf-8", errors="replace"))
                    if msg.get("echo") == echo_id:
                        return msg
                except Exception:
                    continue
        raise RuntimeError("等待 OneBot WebSocket 响应超时")
    finally:
        try:
            sock.close()
        except Exception:
            pass


def _send_onebot_v11(cfg: dict, digest: dict) -> dict:
    base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
    token = str(cfg.get("token") or "").strip()
    target_type = str(cfg.get("target_type") or "private").strip()
    target_id = str(cfg.get("target_id") or "").strip()
    if not base_url or not target_id.isdigit():
        raise ValueError("请填写 OneBot 地址（支持 http:// 或 ws://）与接收 QQ 号或群号")

    if target_type == "group":
        action = "send_group_msg"
        payload = {"group_id": int(target_id), "message": digest["text"]}
    else:
        action = "send_private_msg"
        payload = {"user_id": int(target_id), "message": digest["text"]}

    if base_url.lower().startswith(("ws://", "wss://")):
        data = _ws_send_onebot_action(base_url, action, payload, token=token, timeout=12.0)
    else:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        endpoint = f"{base_url}/{action}"
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs = {"Content-Type": "application/json; charset=utf-8", **headers}
        req = urllib.request.Request(endpoint, data=raw, headers=hdrs, method="POST")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=12.0) as resp:
            body = resp.read(200_000).decode("utf-8", errors="replace")
        data = json.loads(body)

    if str(data.get("status") or "").lower() not in ("ok", "") and data.get("retcode", 0) != 0:
        raise RuntimeError(f"OneBot 返回失败：{data.get('message') or data.get('wording') or str(data)[:160]}")
    return {"ok": True, "detail": f"已通过 OneBot 发往 {target_id}"}


def _send_satori(cfg: dict, digest: dict) -> dict:
    """Satori v1 HTTP API (Koishi / Chronocat / LLBot Satori / multi-platform bots)."""
    base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
    token = str(cfg.get("token") or "").strip()
    platform = str(cfg.get("platform") or "onebot").strip()
    self_id = str(cfg.get("self_id") or "").strip()
    channel_id = str(cfg.get("channel_id") or "").strip()
    if not base_url or not channel_id:
        raise ValueError("请填写 Satori 服务地址与目标频道/会话 ID（channel_id）")

    endpoint = base_url if base_url.endswith("/message.create") else (
        f"{base_url}/message.create" if base_url.endswith("/v1") else f"{base_url}/v1/message.create"
    )
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if platform:
        headers["X-Platform"] = platform
        headers["Satori-Platform"] = platform
    if self_id:
        headers["X-Self-ID"] = self_id
        headers["Satori-User-ID"] = self_id

    _post_json(
        endpoint,
        {"channel_id": channel_id, "content": digest["text"]},
        headers=headers,
        bypass_proxy=_is_loopback_url(endpoint),
    )
    return {"ok": True, "detail": f"已通过 Satori 发往 {channel_id}"}


def _send_milky(cfg: dict, digest: dict) -> dict:
    """Milky HTTP protocol (Lagrange.Milky / LLBot Milky)."""
    base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
    token = str(cfg.get("token") or "").strip()
    target_type = str(cfg.get("target_type") or "private").strip()
    target_id = str(cfg.get("target_id") or "").strip()
    if not base_url or not target_id.isdigit():
        raise ValueError("请填写 Milky 服务地址与接收 QQ 号或群号")

    api_root = base_url if base_url.endswith("/api") else f"{base_url}/api"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    segments = [{"type": "text", "data": {"text": digest["text"]}}]
    if target_type == "group":
        endpoint = f"{api_root}/send_group_message"
        payload = {"group_id": int(target_id), "message": segments}
    else:
        endpoint = f"{api_root}/send_private_message"
        payload = {"user_id": int(target_id), "message": segments}

    _, body = _post_json(endpoint, payload, headers=headers, bypass_proxy=_is_loopback_url(endpoint))
    data = json.loads(body) if body.strip() else {}
    if isinstance(data, dict) and data.get("retcode", data.get("code", 0)) not in (0, None):
        raise RuntimeError(f"Milky 返回错误：{data.get('message') or body[:160]}")
    return {"ok": True, "detail": f"已通过 Milky 发往 {target_id}"}


def _send_qq_official(cfg: dict, digest: dict) -> dict:
    """QQ Open Platform Official Bot OpenAPI v2 (bots.qq.com -> api.sgroup.qq.com)."""
    app_id = str(cfg.get("app_id") or "").strip()
    client_secret = str(cfg.get("client_secret") or "").strip()
    target_type = str(cfg.get("target_type") or "group").strip()  # user | group | channel
    target_id = str(cfg.get("target_id") or "").strip()
    sandbox = bool(cfg.get("sandbox", False))
    if not app_id or not client_secret or not target_id:
        raise ValueError("请填写 QQ 官方机器人的 AppID、ClientSecret 和目标 OpenID / 子频道 ID")

    # 1. Exchange AppID + ClientSecret for official access token
    _, tok_body = _post_json(
        "https://bots.qq.com/app/getAppAccessToken",
        {"appId": app_id, "clientSecret": client_secret},
        timeout=12.0,
    )
    tok_data = json.loads(tok_body)
    access_token = str(tok_data.get("access_token") or "").strip()
    if not access_token:
        raise RuntimeError(f"获取 QQ 官方机器人令牌失败：{tok_data.get('message') or tok_body[:160]}")

    api_host = "https://sandbox.api.sgroup.qq.com" if sandbox else "https://api.sgroup.qq.com"
    headers = {"Authorization": f"QQBot {access_token}"}
    if target_type == "channel":
        endpoint = f"{api_host}/channels/{urllib.parse.quote(target_id, safe='')}/messages"
        payload = {"content": digest["text"]}
    elif target_type == "user":
        endpoint = f"{api_host}/v2/users/{urllib.parse.quote(target_id, safe='')}/messages"
        payload = {"content": digest["text"], "msg_type": 0}
    else:
        endpoint = f"{api_host}/v2/groups/{urllib.parse.quote(target_id, safe='')}/messages"
        payload = {"content": digest["text"], "msg_type": 0}

    try:
        _, body = _post_json(endpoint, payload, headers=headers, timeout=12.0)
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read(500).decode("utf-8", errors="replace")
        except Exception:
            pass
        if "40034122" in err_body or "主动消息" in err_body or exc.code == 400:
            raise RuntimeError(
                f"QQ 官方平台拒绝了本次主动推送（可能是单聊/群聊主动消息冷却、未开启主动消息权限或 IP 不在白名单）：{err_body[:180]}"
            ) from exc
        raise
    return {"ok": True, "detail": f"已通过 QQ 官方机器人发往 {target_id}"}


def _send_telegram(cfg: dict, digest: dict) -> dict:
    token = str(cfg.get("bot_token") or "").strip()
    chat_id = str(cfg.get("chat_id") or "").strip()
    if not token or not chat_id:
        raise ValueError("请填写 Telegram Bot Token 与 Chat ID")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    _, body = _post_json(url, {"chat_id": chat_id, "text": digest["text"], "disable_web_page_preview": True})
    data = json.loads(body)
    if not data.get("ok"):
        raise RuntimeError(f"Telegram 返回错误：{data.get('description') or body[:160]}")
    return {"ok": True, "detail": "已发送 Telegram"}


def _send_discord(cfg: dict, digest: dict) -> dict:
    url = str(cfg.get("webhook_url") or "").strip()
    if not url:
        raise ValueError("请填写 Discord Webhook 地址")
    _post_json(url, {"content": digest["markdown"][:1900]})
    return {"ok": True, "detail": "已发送 Discord"}


def _send_generic_webhook(cfg: dict, digest: dict) -> dict:
    url = str(cfg.get("url") or "").strip()
    header_token = str(cfg.get("token") or "").strip()
    if not url:
        raise ValueError("请填写 Webhook 地址")
    headers = {"Authorization": f"Bearer {header_token}"} if header_token else {}
    _post_json(
        url,
        {
            "app": "Perch",
            "title": digest["title"],
            "text": digest["text"],
            "markdown": digest["markdown"],
            "count": digest["count"],
            "first_url": digest["first_jump_url"],
            "timestamp": db.now_ts(),
        },
        headers=headers,
    )
    return {"ok": True, "detail": "已发送自定义 Webhook"}


_SENDERS = {
    "desktop_toast": _send_desktop_toast,
    "smtp_email": _send_smtp_email,
    "weixin_ilink": _send_weixin_ilink,
    "wecom": _send_wecom,
    "feishu": _send_feishu,
    "dingtalk": _send_dingtalk,
    "bark": _send_bark,
    "ntfy": _send_ntfy,
    "serverchan": _send_serverchan,
    "wxpusher": _send_wxpusher,
    "pushplus": _send_pushplus,
    "onebot_v11": _send_onebot_v11,
    "satori": _send_satori,
    "milky": _send_milky,
    "qq_official": _send_qq_official,
    "telegram": _send_telegram,
    "discord": _send_discord,
    "webhook": _send_generic_webhook,
}


def _channel_target_hint(channel: dict) -> str:
    cfg = channel.get("config") or {}
    for k in ("base_url", "webhook_url", "url", "host"):
        val = str(cfg.get(k) or "").strip()
        if val:
            parsed = urllib.parse.urlsplit(val)
            return parsed.netloc or val[:48]
    if channel.get("kind") == "smtp_email":
        preset = SMTP_PRESETS.get(str(cfg.get("preset") or "qq")) or {}
        return str(cfg.get("host") or preset.get("host") or "SMTP 邮箱")
    if channel.get("kind") == "qq_official":
        return "QQ 开放平台"
    if channel.get("kind") == "weixin_ilink":
        return "微信官方 iLink"
    return ""


def dispatch_channel(channel: dict, digest: dict) -> dict:
    kind = str(channel.get("kind") or "")
    fn = _SENDERS.get(kind)
    if not fn:
        return {"ok": False, "error": f"不支持的通知类型：{kind}"}
    try:
        return fn(channel.get("config") or {}, digest)
    except Exception as exc:
        return {"ok": False, "error": humanize_error(exc, _channel_target_hint(channel))}


_delivery_lock = threading.RLock()


def flush_pending_notifications(db_path: Path | None = None, *, dry_run: bool = False) -> dict:
    with _delivery_lock:
        video = _flush_video(db_path, dry_run=dry_run)
        pm = _flush_pm(db_path, dry_run=dry_run)
    result = dict(video, ok=video["ok"] and pm["ok"], pm_notify=pm)
    for key in ("sent", "deliveries"):
        result[key] = video.get(key, 0) + pm.get(key, 0)
    if result["sent"]:
        result.pop("skipped", None)
    return result


def _flush_video(db_path: Path | None = None, *, dry_run: bool = False) -> dict:
    """Deliver pending non-baseline signals across all enabled BYOC channels idempotently."""
    db.init_db(db_path)
    channels = [c for c in db.list_notify_channels(db_path) if c.get("enabled")]
    if not channels:
        return {"ok": True, "sent": 0, "skipped": "no_enabled_channels"}

    conn = db.get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT * FROM signals
            WHERE is_baseline = 0 AND notify_status = 'pending'
            ORDER BY
              CASE priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END ASC,
              source_ts DESC, id DESC
            LIMIT 25
            """
        ).fetchall()
        if not rows:
            return {"ok": True, "sent": 0, "skipped": "no_pending"}

        signals = [db.row_to_signal(r) for r in rows]
        tkeys = list({s["target_key"] for s in signals})
        ph = ",".join("?" for _ in tkeys)
        trows = conn.execute(f"SELECT * FROM targets WHERE target_key IN ({ph})", tkeys).fetchall()
        tmap = {r["target_key"]: db.row_to_target(r) for r in trows}

        sig_ids = [s["id"] for s in signals]
        sph = ",".join("?" for _ in sig_ids)
        drows = conn.execute(
            f"SELECT signal_id, channel_id, status FROM notify_deliveries WHERE signal_id IN ({sph})",
            sig_ids,
        ).fetchall()
        delivered_set = {(int(r["signal_id"]), str(r["channel_id"])) for r in drows if r["status"] == "sent"}
    finally:
        conn.close()

    if dry_run:
        digest = format_digest(signals, tmap)
        return {
            "ok": True,
            "dry_run": True,
            "count": len(signals),
            "channels": [c["id"] for c in channels],
            "preview": digest["text"],
        }

    now = db.now_ts()
    per_channel_results: list[dict] = []
    any_sent_count = 0

    for ch in channels:
        ch_id = ch["id"]
        ch_signals = [s for s in signals if (s["id"], ch_id) not in delivered_set]
        if not ch_signals:
            continue
        digest = format_digest(ch_signals, tmap)
        digest["_db_path"] = db_path
        res = dispatch_channel(ch, digest)
        ok = bool(res.get("ok"))
        err = str(res.get("error") or "")

        conn = db.get_conn(db_path)
        try:
            if ok:
                for s in ch_signals:
                    conn.execute(
                        """
                        INSERT INTO notify_deliveries(signal_id, channel_id, status, sent_at, error)
                        VALUES (?, ?, 'sent', ?, '')
                        ON CONFLICT(signal_id, channel_id) DO UPDATE SET status='sent', sent_at=excluded.sent_at, error=''
                        """,
                        (s["id"], ch_id, now),
                    )
                    delivered_set.add((s["id"], ch_id))
                conn.execute(
                    "UPDATE notify_channels SET last_ok_at = ?, last_error = '' WHERE id = ?",
                    (now, ch_id),
                )
                any_sent_count += len(ch_signals)
            else:
                conn.execute(
                    "UPDATE notify_channels SET last_error = ? WHERE id = ?",
                    (err[:400], ch_id),
                )
            conn.execute(
                """
                INSERT INTO notify_logs(created_at, channel_id, channel_name, ok, signal_count, summary, error)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (now, ch_id, ch["name"], 1 if ok else 0, len(ch_signals), digest["text"][:320], err[:400]),
            )
            conn.commit()
        finally:
            conn.close()

        per_channel_results.append({"channel_id": ch_id, "name": ch["name"], "ok": ok, "error": err})

    # Mark signals as 'sent' once ALL enabled channels have delivered them
    enabled_ids = [c["id"] for c in channels]
    fully_sent_ids = [
        s["id"] for s in signals if all((s["id"], cid) in delivered_set for cid in enabled_ids)
    ]
    if fully_sent_ids:
        conn = db.get_conn(db_path)
        try:
            ph_done = ",".join("?" for _ in fully_sent_ids)
            conn.execute(
                f"UPDATE signals SET notify_status = 'sent', notified_at = ? WHERE id IN ({ph_done})",
                [now] + fully_sent_ids,
            )
            conn.commit()
        finally:
            conn.close()

    all_ok = all(r["ok"] for r in per_channel_results) if per_channel_results else True
    return {"ok": all_ok, "sent": len(fully_sent_ids), "deliveries": any_sent_count,
            "channels": per_channel_results}


def flush_pending_pm_notifications(db_path: Path | None = None, *, dry_run: bool = False) -> dict:
    with _delivery_lock:
        return _flush_pm(db_path, dry_run=dry_run)


def _flush_pm(db_path, *, dry_run):
    db.init_db(db_path)
    prefs = db.get_settings(db_path)
    external = prefs.get("pm_external_notifications") is True
    boundary = int(prefs.get("pm_external_after_id") or 0)
    channels = [c for c in db.list_notify_channels(db_path) if c.get("enabled")
                and (c["kind"] == "desktop_toast" or external)]

    def eligible(m, ch):
        return ch["kind"] == "desktop_toast" or m["id"] > boundary
    if not channels:
        return {"ok": True, "sent": 0, "skipped": "no_enabled_channels"}

    conn = db.get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT m.* FROM pm_messages m
            JOIN pm_rules r ON r.id = m.rule_id
            WHERE m.is_baseline = 0 AND m.notify_status = 'pending' AND r.muted = 0 AND r.enabled = 1
            ORDER BY m.source_ts DESC, m.id DESC
            LIMIT 25
            """
        ).fetchall()
        if not rows:
            return {"ok": True, "sent": 0, "skipped": "no_pending_pm"}

        pm_msgs = [db.row_to_pm_message(r) for r in rows]
        rids = list({m["rule_id"] for m in pm_msgs})
        ph = ",".join("?" for _ in rids)
        rrows = conn.execute(f"SELECT * FROM pm_rules WHERE id IN ({ph})", rids).fetchall()
        rmap = {r["id"]: db.row_to_pm_rule(r) for r in rrows}

        mids = [m["id"] for m in pm_msgs]
        mph = ",".join("?" for _ in mids)
        drows = conn.execute(
            f"SELECT pm_msg_id, channel_id, status FROM pm_notify_deliveries WHERE pm_msg_id IN ({mph})",
            mids,
        ).fetchall()
        delivered_set = {(int(r["pm_msg_id"]), str(r["channel_id"])) for r in drows if r["status"] == "sent"}
    finally:
        conn.close()

    if dry_run:
        digest = format_pm_digest(pm_msgs, rmap)
        return {"ok": True, "dry_run": True, "count": len(pm_msgs), "preview": digest["text"]}

    now = db.now_ts()
    per_channel_results: list[dict] = []
    any_sent_count = 0

    for ch in channels:
        ch_id = ch["id"]
        ch_msgs = [m for m in pm_msgs if eligible(m, ch) and (m["id"], ch_id) not in delivered_set]
        if ch["kind"] != "desktop_toast":
            current = db.get_settings(db_path)
            if current.get("pm_external_notifications") is not True or current.get("pm_external_after_id") != boundary:
                continue
        if not ch_msgs:
            continue
        digest = format_pm_digest(ch_msgs, rmap)
        digest["_db_path"] = db_path
        res = dispatch_channel(ch, digest)
        ok = bool(res.get("ok"))
        err = str(res.get("error") or "")

        conn = db.get_conn(db_path)
        try:
            if ok:
                for m in ch_msgs:
                    conn.execute(
                        """
                        INSERT INTO pm_notify_deliveries(pm_msg_id, channel_id, status, sent_at, error)
                        VALUES (?, ?, 'sent', ?, '')
                        ON CONFLICT(pm_msg_id, channel_id) DO UPDATE SET status='sent', sent_at=excluded.sent_at, error=''
                        """,
                        (m["id"], ch_id, now),
                    )
                    delivered_set.add((m["id"], ch_id))
                conn.execute("UPDATE notify_channels SET last_ok_at = ?, last_error = '' WHERE id = ?", (now, ch_id))
                any_sent_count += len(ch_msgs)
            else:
                conn.execute("UPDATE notify_channels SET last_error = ? WHERE id = ?", (err[:400], ch_id))
            conn.execute(
                """
                INSERT INTO notify_logs(created_at, channel_id, channel_name, ok, signal_count, summary, error)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (now, ch_id, ch["name"], 1 if ok else 0, len(ch_msgs), f"私信提醒 · {len(ch_msgs)} 条", err[:400]),
            )
            conn.commit()
        finally:
            conn.close()

        per_channel_results.append({"channel_id": ch_id, "name": ch["name"], "ok": ok, "error": err})

    fully_sent_ids = [
        m["id"] for m in pm_msgs if all((m["id"], ch["id"]) in delivered_set
                                       for ch in channels if eligible(m, ch))
    ]
    if fully_sent_ids:
        conn = db.get_conn(db_path)
        try:
            ph_done = ",".join("?" for _ in fully_sent_ids)
            conn.execute(
                f"UPDATE pm_messages SET notify_status = 'sent', notified_at = ? WHERE id IN ({ph_done})",
                [now] + fully_sent_ids,
            )
            conn.commit()
        finally:
            conn.close()

    all_ok = all(r["ok"] for r in per_channel_results) if per_channel_results else True
    return {"ok": all_ok, "sent": len(fully_sent_ids), "deliveries": any_sent_count, "channels": per_channel_results}


def send_test_channel(channel_id: str, db_path: Path | None = None) -> dict:
    db.init_db(db_path)
    target_ch = None
    for c in db.list_notify_channels(db_path):
        if c["id"] == channel_id:
            target_ch = c
            break
    if not target_ch:
        return {"ok": False, "error": "找不到该通知渠道"}

    targets = db.list_targets_with_counts(db_path)
    watching = [t for t in targets if t.get("status") == "watching"]
    sample = (
        f"当前正在蹲守 {len(watching)} 条内容（如《{watching[0]['title'][:24]}》）"
        if watching
        else "当前清单为空，粘贴任意 B 站链接即可开始蹲守"
    )
    digest = {
        "title": "Perch · 测试提醒",
        "toast_body": f"提醒通道已连通！{sample}",
        "text": f"【Perch · 测试提醒】\n通道「{target_ch['name']}」已连通！\n{sample}。\n后续有新回复、置顶更新或简介修改时，会第一时间在这里提醒你。",
        "markdown": f"### Perch · 测试提醒\n\n通道 **{target_ch['name']}** 已连通！\n\n> {sample}。",
        "html": (
            "<div style='font-family:-apple-system,Segoe UI,Microsoft YaHei,sans-serif;padding:16px;background:#f8f5ef;border-radius:10px;'>"
            f"<h3 style='margin:0 0 8px;color:#1f1d1a;'>Perch · 测试提醒</h3>"
            f"<p style='color:#44403c;margin:0 0 6px;'>通道 <b>{html.escape(target_ch['name'])}</b> 已连通！</p>"
            f"<p style='color:#78716c;margin:0;font-size:13px;'>{html.escape(sample)}。</p>"
            "</div>"
        ),
        "first_target_key": watching[0]["target_key"] if watching else "",
        "first_jump_url": watching[0]["jump_url"] if watching else "https://www.bilibili.com/",
        "category": "test",
        "badge_text": "测试提醒",
        "tags": [target_ch["name"]],
        "is_test": True,
        "count": 1,
    }

    res = dispatch_channel(target_ch, digest)
    now = db.now_ts()
    conn = db.get_conn(db_path)
    try:
        if res.get("ok"):
            conn.execute("UPDATE notify_channels SET last_ok_at = ?, last_error = '' WHERE id = ?", (now, channel_id))
        else:
            conn.execute("UPDATE notify_channels SET last_error = ? WHERE id = ?", (str(res.get("error") or "")[:400], channel_id))
        conn.execute(
            "INSERT INTO notify_logs(created_at, channel_id, channel_name, ok, signal_count, summary, error) VALUES (?, ?, ?, ?, 0, ?, ?)",
            (now, channel_id, target_ch["name"], 1 if res.get("ok") else 0, "测试通知", str(res.get("error") or "")[:400]),
        )
        conn.commit()
    finally:
        conn.close()
    return res


def build_rss_xml(db_path: Path | None = None, limit: int = 30) -> str:
    """Built-in zero-config local RSS 2.0 feed of new Perch signals."""
    db.init_db(db_path)
    conn = db.get_conn(db_path)
    try:
        rows = conn.execute(
            """
            SELECT s.*, t.title AS target_title, t.author AS target_author
            FROM signals s
            JOIN targets t ON t.target_key = s.target_key
            WHERE s.is_baseline = 0
            ORDER BY s.source_ts DESC, s.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    finally:
        conn.close()

    items_xml = []
    for r in rows:
        ch_label = CHANNEL_LABELS.get(r["channel"], "更新")
        item_title = f"《{r['target_title']}》· {ch_label}"
        link = r["jump_url"] or "https://www.bilibili.com/"
        desc = r["content"] or r["title"]
        pub_date = formatdate(int(r["source_ts"] or db.now_ts()), localtime=True)
        guid = r["fingerprint"]
        items_xml.append(
            "    <item>\n"
            f"      <title>{xml_escape(item_title)}</title>\n"
            f"      <link>{xml_escape(link)}</link>\n"
            f"      <guid isPermaLink=\"false\">{xml_escape(guid)}</guid>\n"
            f"      <pubDate>{xml_escape(pub_date)}</pubDate>\n"
            f"      <description>{xml_escape(desc)}</description>\n"
            "    </item>"
        )

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        "  <channel>\n"
        "    <title>Perch · B站蹲更雷达</title>\n"
        "    <link>https://www.bilibili.com/</link>\n"
        "    <description>Perch 本地实时蹲更动态源</description>\n"
        + "\n".join(items_xml)
        + "\n  </channel>\n</rss>\n"
    )
