"""Strictly read-only Bilibili API client with empirical Tier-0 / Tier-1 cookie routing.

Key verified rules (do not break):
1. When unauthenticated (Tier 0):
   - /x/v2/reply/main MUST be called with NO cookie (adding guest buvid3 without SESSDATA
     causes Bilibili to throttle 20 replies down to 3!).
   - /x/polymer/web-dynamic/v1/feed/space, /x/polymer/web-dynamic/v1/detail,
     /x/v2/reply/reply, and /x/web-interface/wbi/search/type MUST use guest buvid3/buvid4 + WBI!
   - /x/web-interface/view and public /x/v3/fav/* work with NO cookie.
2. When authenticated (Tier 1):
   - Full user Cookie is attached, automatically falling back to Tier 0 if expired (-101).
3. Only HTTP GET requests exist in this module — zero write endpoints.
"""

from __future__ import annotations

import re
import time
import urllib.parse

from perch import auth, network

_RATE_LIMIT_CODES = {-352, -412, -509, -799}


def _check_bili_code(resp: dict, context: str, allow_codes: set[int] | None = None) -> int:
    code = int(resp.get("code") if resp.get("code") is not None else -1)
    if code == 0 or (allow_codes and code in allow_codes):
        return code
    if code in _RATE_LIMIT_CODES:
        raise network.RateLimitError(
            f"{context}触发 B 站限流（code={code}）",
            code=code,
        )
    raise RuntimeError(f"{context}失败：{resp.get('message') or code} (code={code})")


def _logged_in_cookie() -> str:
    cred = auth.load_session()
    if cred and cred.get("sessdata"):
        return auth.build_cookie_header(cred)
    return ""


def _guest_or_user_cookie() -> str:
    ck = _logged_in_cookie()
    if ck:
        return ck
    return auth.get_guest_cookie_header()


def _bare_or_user_cookie() -> str:
    """Use logged-in cookie if present; otherwise strictly empty string (prevents 3-reply throttle)."""
    return _logged_in_cookie()


def _get_wbi_json(base_url: str, params: dict, *, cookie: str, referer: str = "https://www.bilibili.com/") -> dict:
    signed = auth.wbi_sign_params(params, cookie=cookie)
    url = f"{base_url}?{urllib.parse.urlencode(signed)}"
    resp = network.bili_get_json(url, cookie=cookie, referer=referer, timeout=12.0)
    # Retry once with refreshed WBI key if -352 on stale mixin key
    if resp.get("code") == -352:
        auth.get_wbi_mixin_key(cookie=cookie, force=True)
        signed = auth.wbi_sign_params(params, cookie=cookie)
        url = f"{base_url}?{urllib.parse.urlencode(signed)}"
        resp = network.bili_get_json(url, cookie=cookie, referer=referer, timeout=12.0)
    return resp


# ===== Universal Input Resolution =====

def resolve_target(raw_input: str) -> dict:
    """Resolve any Bilibili video/dynamic/article URL, share text, short link, or ID."""
    text = str(raw_input or "").strip()
    if not text:
        raise ValueError("请粘贴 B 站视频、动态或专栏链接")

    # Expand b23.tv / bili2233.cn short URL first if no explicit ID is visible
    expanded = text
    short_m = re.search(r"https?://(?:b23\.tv|bili2233\.cn)/[0-9A-Za-z]+", text)
    if short_m and not re.search(r"\b(BV[0-9A-Za-z]{10}|cv\d{5,})\b", text, re.IGNORECASE):
        try:
            final_url = network.resolve_redirect_url(short_m.group(0))
            expanded = f"{text}\n{final_url}"
        except Exception as exc:
            raise ValueError(f"短链展开失败：{exc}") from exc

    # 1. Video BV
    m_bv = re.search(r"\b(BV[0-9A-Za-z]{10})\b", expanded)
    if m_bv:
        bvid = m_bv.group(1)
        return {"target_type": "video", "target_key": bvid, "bvid": bvid}

    # 2. Video av
    m_av = re.search(r"\bav(\d+)\b", expanded, re.IGNORECASE)
    if m_av:
        aid = int(m_av.group(1))
        info = fetch_video_view(aid=aid)
        bvid = str(info.get("bvid") or "")
        if bvid:
            return {"target_type": "video", "target_key": bvid, "bvid": bvid}

    # 3. Dynamic / Opus
    m_dyn = re.search(r"(?:t\.bilibili\.com/|bilibili\.com/opus/)(\d{12,24})", expanded, re.IGNORECASE)
    if m_dyn:
        did = m_dyn.group(1)
        return {"target_type": "dynamic", "target_key": f"dyn:{did}", "dynamic_id": did}

    # 4. Article / Column
    m_cv = re.search(r"(?:bilibili\.com/read/cv|\bcv)(\d{4,12})\b", expanded, re.IGNORECASE)
    if m_cv:
        cvid = int(m_cv.group(1))
        return {"target_type": "article", "target_key": f"cv{cvid}", "cvid": cvid}

    raise ValueError("未能识别链接，请粘贴 B 站视频（BV）、动态或专栏链接")


def extract_uid_from_text(raw_input: str) -> int | None:
    text = str(raw_input or "").strip()
    if not text:
        return None
    if text.isdigit() and 1 <= len(text) <= 18:
        return int(text)
    expanded = text
    short_m = re.search(r"https?://(?:b23\.tv|bili2233\.cn)/[0-9A-Za-z]+", text)
    if short_m and "space.bilibili.com" not in text:
        try:
            expanded = network.resolve_redirect_url(short_m.group(0))
        except Exception:
            pass
    m_space = re.search(r"space\.bilibili\.com/(\d{1,18})", expanded, re.IGNORECASE)
    if m_space:
        return int(m_space.group(1))
    m_uid = re.search(r"\bUID[:：\s]*(\d{1,18})\b", expanded, re.IGNORECASE)
    if m_uid:
        return int(m_uid.group(1))
    return None


def search_users_by_nickname(keyword: str, limit: int = 8) -> list[dict]:
    """Zero-login capable Bilibili user search by nickname (guest buvid3/4 + WBI)."""
    q = str(keyword or "").strip()
    if not q:
        return []
    ck = _guest_or_user_cookie()
    resp = _get_wbi_json(
        "https://api.bilibili.com/x/web-interface/wbi/search/type",
        {"search_type": "bili_user", "keyword": q, "page": 1, "page_size": max(5, min(20, limit))},
        cookie=ck,
        referer="https://search.bilibili.com/",
    )
    _check_bili_code(resp, "搜索 B 站用户")
    raw_items = (resp.get("data") or {}).get("result") or []
    out: list[dict] = []
    for it in raw_items[:limit]:
        mid = int(it.get("mid") or 0)
        if not mid:
            continue
        out.append({
            "uid": mid,
            "uname": str(it.get("uname") or ""),
            "face": network.normalize_bili_pic(str(it.get("upic") or "")),
            "sign": str(it.get("usign") or "")[:80],
            "fans": int(it.get("fans") or 0),
        })
    return out


# ===== Video / Dynamic / Article Fetchers =====

def fetch_video_view(*, bvid: str = "", aid: int = 0) -> dict:
    if bvid:
        url = f"https://api.bilibili.com/x/web-interface/view?bvid={urllib.parse.quote(bvid)}"
    elif aid:
        url = f"https://api.bilibili.com/x/web-interface/view?aid={int(aid)}"
    else:
        raise ValueError("缺少 bvid 或 aid")
    resp = network.bili_get_json(url, cookie=_bare_or_user_cookie(), timeout=12.0)
    _check_bili_code(resp, f"获取视频信息({bvid or aid})")
    data = resp.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("视频数据为空")
    return data


def fetch_dynamic_detail(dynamic_id: str) -> dict:
    ck = _guest_or_user_cookie()
    resp = _get_wbi_json(
        "https://api.bilibili.com/x/polymer/web-dynamic/v1/detail",
        {"id": str(dynamic_id)},
        cookie=ck,
        referer=f"https://t.bilibili.com/{dynamic_id}",
    )
    _check_bili_code(resp, f"获取动态详情({dynamic_id})")
    item = (resp.get("data") or {}).get("item")
    if not isinstance(item, dict):
        raise RuntimeError("未找到该动态或已被删除")
    return item


def fetch_article_info(cvid: int) -> dict:
    url = f"https://api.bilibili.com/x/article/viewinfo?id={int(cvid)}"
    resp = network.bili_get_json(url, cookie=_bare_or_user_cookie(), timeout=12.0)
    _check_bili_code(resp, f"获取专栏信息(cv{cvid})")
    data = resp.get("data")
    if not isinstance(data, dict):
        raise RuntimeError("未找到该专栏")
    return data


def fetch_reply_main(oid: int | str, *, reply_type: int = 1, mode: int = 2, ps: int = 30, next_cursor: int = 0) -> dict:
    """Fetch main comments. Uses bare anonymous (NO cookie) in Tier 0 to receive full 20 replies!"""
    url = (
        f"https://api.bilibili.com/x/v2/reply/main"
        f"?type={int(reply_type)}&oid={urllib.parse.quote(str(oid))}&mode={int(mode)}&next={int(next_cursor)}&ps={int(ps)}"
    )
    resp = network.bili_get_json(url, cookie=_bare_or_user_cookie(), timeout=12.0)
    code = _check_bili_code(resp, f"拉取评论区(oid={oid})", allow_codes={12002, 12061})
    if code in (12002, 12061):
        return {}
    return resp.get("data") or {}


def fetch_sub_replies(
    oid: int | str,
    root_rpid: int,
    *,
    reply_type: int = 1,
    max_pages: int = 3,
) -> list[dict]:
    collected: list[dict] = []
    seen: set[int] = set()
    ck = _guest_or_user_cookie()
    for pn in range(1, max_pages + 1):
        url = (
            f"https://api.bilibili.com/x/v2/reply/reply"
            f"?type={int(reply_type)}&oid={urllib.parse.quote(str(oid))}&root={int(root_rpid)}&ps=20&pn={pn}"
        )
        resp = network.bili_get_json(url, cookie=ck, timeout=12.0)
        if resp.get("code") in _RATE_LIMIT_CODES:
            raise network.RateLimitError(f"拉取楼中楼触发限流 (code={resp.get('code')})", code=int(resp["code"]))
        if resp.get("code") != 0:
            break
        data = resp.get("data") or {}
        replies = data.get("replies") or []
        if not replies:
            break
        for sr in replies:
            srpid = int(sr.get("rpid") or 0)
            if srpid and srpid not in seen:
                seen.add(srpid)
                collected.append(sr)
        total = int(((data.get("page") or {}).get("count")) or 0)
        if pn * 20 >= total:
            break
        time.sleep(0.15)
    return collected


def parse_dynamic_item(it: dict) -> dict | None:
    did = str(it.get("id_str") or "").strip()
    if not did:
        return None
    modules = it.get("modules") or {}
    mod_author = modules.get("module_author") or {}
    mod_dyn = modules.get("module_dynamic") or {}
    basic = it.get("basic") or {}
    pub_ts = int(mod_author.get("pub_ts") or 0)
    author_name = str(mod_author.get("name") or "")
    author_mid = int(mod_author.get("mid") or 0)

    texts: list[str] = []
    extra_urls: list[str] = []
    images: list[str] = []
    dyn_title = ""
    jump_url = f"https://t.bilibili.com/{did}"
    dyn_kind = "动态"

    desc_obj = mod_dyn.get("desc") or {}
    if desc_obj.get("text"):
        texts.append(str(desc_obj["text"]))
    for node in (desc_obj.get("rich_text_nodes") or []):
        if node.get("jump_url"):
            u = str(node["jump_url"])
            if u.startswith("//"):
                u = "https:" + u
            extra_urls.append(u)

    major = mod_dyn.get("major") or {}
    major_type = str(major.get("type") or "")
    archive_bvid = ""
    if major_type == "MAJOR_TYPE_ARCHIVE":
        arc = major.get("archive") or {}
        dyn_kind = "新视频"
        dyn_title = str(arc.get("title") or "")
        if arc.get("desc"):
            texts.append(str(arc["desc"]))
        if arc.get("bvid"):
            archive_bvid = str(arc["bvid"])
            jump_url = f"https://www.bilibili.com/video/{archive_bvid}"
            extra_urls.append(jump_url)
        if arc.get("cover"):
            images.append(network.normalize_bili_pic(str(arc["cover"])))
    elif major_type == "MAJOR_TYPE_OPUS":
        opus = major.get("opus") or {}
        dyn_kind = "图文动态"
        dyn_title = str(opus.get("title") or "")
        summary = opus.get("summary") or {}
        if summary.get("text"):
            texts.append(str(summary["text"]))
        if opus.get("jump_url"):
            u = str(opus["jump_url"])
            jump_url = ("https:" + u) if u.startswith("//") else u
        for pic in (opus.get("pics") or [])[:4]:
            if pic.get("url"):
                images.append(network.normalize_bili_pic(str(pic["url"])))
    elif major_type == "MAJOR_TYPE_DRAW":
        draw = major.get("draw") or {}
        dyn_kind = "图文动态"
        for item_p in (draw.get("items") or [])[:4]:
            if item_p.get("src"):
                images.append(network.normalize_bili_pic(str(item_p["src"])))
    elif major_type == "MAJOR_TYPE_ARTICLE":
        art = major.get("article") or {}
        dyn_kind = "新专栏"
        dyn_title = str(art.get("title") or "")
        if art.get("desc"):
            texts.append(str(art["desc"]))
        if art.get("jump_url"):
            u = str(art["jump_url"])
            jump_url = ("https:" + u) if u.startswith("//") else u

    body = "\n".join(t.strip() for t in texts if t and t.strip()).strip()
    if not body and dyn_title:
        body = dyn_title

    return {
        "id": did,
        "kind": dyn_kind,
        "title": dyn_title,
        "body": body,
        "author": author_name,
        "author_mid": author_mid,
        "pub_ts": pub_ts,
        "extra_urls": extra_urls,
        "images": images,
        "jump_url": jump_url,
        "archive_bvid": archive_bvid,
        "comment_id_str": str(basic.get("comment_id_str") or ""),
        "comment_type": int(basic.get("comment_type") or 17),
    }


def fetch_up_dynamics(mid: int) -> list[dict]:
    """Fetch UP space dynamics using guest buvid3/4 + WBI (or Tier 1 session if logged in)."""
    if not mid:
        return []
    ck = _guest_or_user_cookie()
    try:
        resp = _get_wbi_json(
            "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space",
            {"host_mid": int(mid)},
            cookie=ck,
            referer=f"https://space.bilibili.com/{mid}/dynamic",
        )
    except network.RateLimitError:
        # Don't fail the whole video scan just because space dynamics throttled in zero-login mode
        return []
    if resp.get("code") != 0:
        return []
    items = ((resp.get("data") or {}).get("items")) or []
    parsed: list[dict] = []
    for it in items[:10]:
        p = parse_dynamic_item(it)
        if p:
            parsed.append(p)
    return parsed


# ===== Public & Private Fav Folders =====

def extract_fav_media_id_from_text(raw_input: str) -> str:
    """Extract public fav folder media_id from favlist URL (?fid=xxx, /mlxxx) or explicit ml/fid token."""
    text = str(raw_input or "").strip()
    if not text:
        return ""
    m_fid = re.search(r"[?&](?:fid|media_id)=(\d{5,18})", text, re.IGNORECASE)
    if m_fid:
        return m_fid.group(1)
    m_ml = re.search(r"(?:/|\b)ml(\d{5,18})\b", text, re.IGNORECASE)
    if m_ml:
        return m_ml.group(1)
    return ""


def fetch_fav_folder_meta(media_id: str, *, prefer_auth: bool = True) -> dict:
    """Fetch a single fav folder's metadata directly by media_id (works anonymously for public folders even if space hides fav list!)."""
    fid = str(media_id or "").strip()
    if not fid.isdigit():
        raise ValueError("无效的收藏夹 ID")
    ck = _logged_in_cookie() if prefer_auth else ""
    url = f"https://api.bilibili.com/x/v3/fav/resource/list?media_id={fid}&pn=1&ps=1&platform=web"
    resp = network.bili_get_json(url, cookie=ck, timeout=10.0)
    if resp.get("code") == -101 and ck:
        resp = network.bili_get_json(url, cookie="", timeout=10.0)
    _check_bili_code(resp, f"读取收藏夹({fid})")
    info = (resp.get("data") or {}).get("info")
    if not isinstance(info, dict):
        raise RuntimeError("该收藏夹为私密状态或不存在（私密收藏夹需扫码登录）")
    upper = info.get("upper") or {}
    attr = int(info.get("attr") or 0)
    return {
        "media_id": str(info.get("id") or fid),
        "title": str(info.get("title") or f"收藏夹 {fid}"),
        "media_count": int(info.get("media_count") or 0),
        "attr": attr,
        "is_public": not bool(attr & 1),
        "owner_uid": int(upper.get("mid") or 0),
        "owner_name": str(upper.get("name") or ""),
    }


def fetch_user_fav_folders(uid: int, *, prefer_auth: bool = True) -> list[dict]:
    """Fetch user's fav folders. Public folders work 100% anonymously; private folders included when logged in."""
    if not uid:
        raise ValueError("请输入有效的 B 站 UID")
    ck = _logged_in_cookie() if prefer_auth else ""
    url = f"https://api.bilibili.com/x/v3/fav/folder/created/list-all?up_mid={int(uid)}"
    resp = network.bili_get_json(url, cookie=ck, timeout=10.0)
    # If logged-in cookie expired (-101), retry anonymously for public folders
    if resp.get("code") == -101 and ck:
        resp = network.bili_get_json(url, cookie="", timeout=10.0)
    _check_bili_code(resp, "读取收藏夹列表")
    items = ((resp.get("data") or {}).get("list")) or []
    out: list[dict] = []
    for f in items:
        attr = int(f.get("attr") or 0)
        # Low bit set means private.
        is_private = bool(attr & 1)
        out.append({
            "media_id": str(f.get("id") or ""),
            "title": str(f.get("title") or ""),
            "media_count": int(f.get("media_count") or 0),
            "attr": attr,
            "is_public": not is_private,
            "owner_uid": int(uid),
        })
    return out


def fetch_fav_folder_videos(media_id: str, *, max_items: int = 30, prefer_auth: bool = True, snapshot: dict | None = None) -> list[dict]:
    """Fetch videos in a fav folder. Public folders work with zero login."""
    ck = _logged_in_cookie() if prefer_auth else ""
    videos: list[dict] = []
    pn = 1
    ps = 20
    total = None
    has_more = True
    consistent = True
    while len(videos) < max_items and pn <= 10:
        url = (
            f"https://api.bilibili.com/x/v3/fav/resource/list"
            f"?media_id={urllib.parse.quote(str(media_id))}&pn={pn}&ps={ps}&platform=web"
        )
        resp = network.bili_get_json(url, cookie=ck, timeout=10.0)
        if resp.get("code") == -101 and ck:
            ck = ""
            resp = network.bili_get_json(url, cookie="", timeout=10.0)
        _check_bili_code(resp, f"读取收藏夹内容({media_id})")
        data = resp.get("data") or {}
        count = (data.get("info") or {}).get("media_count")
        if type(count) is int and count >= 0:
            consistent &= total in (None, count)
            total = count
        else:
            consistent = False
        has_more = data.get("has_more") is not False
        medias = data.get("medias") or []
        if not medias:
            break
        for m in medias:
            bvid = str(m.get("bvid") or m.get("bv_id") or "").strip()
            if not bvid or not bvid.startswith("BV"):
                continue
            if int(m.get("attr") or 0) == 9:
                continue
            upper = m.get("upper") or {}
            videos.append({
                "bvid": bvid,
                "aid": int(m.get("id") or 0),
                "title": str(m.get("title") or ""),
                "author": str(upper.get("name") or ""),
                "author_mid": int(upper.get("mid") or 0),
                "cover": network.normalize_bili_pic(str(m.get("cover") or "")),
                "fav_time": int(m.get("fav_time") or 0),
            })
            if len(videos) >= max_items:
                break
        if not data.get("has_more"):
            break
        pn += 1
        time.sleep(0.2)
    if snapshot is not None:
        if total is not None:
            snapshot["total"] = total
        snapshot["complete"] = consistent and not has_more and total == len(videos) == len({m["bvid"] for m in videos})
    return videos


def extract_comment_pictures(reply_obj: dict) -> list[str]:
    pics = ((reply_obj.get("content") or {}).get("pictures")) or []
    out: list[str] = []
    for p in pics[:4]:
        src = network.normalize_bili_pic(str(p.get("img_src") or ""))
        if src:
            out.append(src)
    return out


def extract_comment_jump_urls(reply_obj: dict) -> list[str]:
    jump = ((reply_obj.get("content") or {}).get("jump_url")) or {}
    out: list[str] = []
    if isinstance(jump, dict):
        for k, v in jump.items():
            if isinstance(v, dict):
                cand = str(v.get("pc_url") or v.get("app_url_schema") or k or "").strip()
            else:
                cand = str(k or "").strip()
            if cand.startswith("http"):
                out.append(cand)
    return out


# ===== Read-Only Bilibili Private Message (PM) & User Profile APIs (Tier 1 Logged-in) =====

def _require_logged_in_cookie(action: str = "读取私信") -> str:
    ck = _logged_in_cookie()
    if not ck:
        raise RuntimeError(f"{action}需要先扫码登录 B 站账号")
    return ck


def parse_pm_msg_content(msg_type: int, raw_content: str) -> tuple[str, list[str]]:
    """Decode Bilibili double-serialized PM content into plain readable text + image URLs."""
    text_raw = str(raw_content or "").strip()
    images: list[str] = []
    obj = None
    if text_raw.startswith("{") and text_raw.endswith("}"):
        try:
            import json as _json
            obj = _json.loads(text_raw)
        except Exception:
            obj = None

    mtype = int(msg_type or 1)
    if mtype == 5:
        return "[对方撤回了一条消息]", []
    if isinstance(obj, dict):
        if mtype == 1:
            return str(obj.get("content") or "").strip(), []
        if mtype == 2:
            img_url = network.normalize_bili_pic(str(obj.get("url") or ""))
            if img_url:
                images.append(img_url)
            return "[图片]", images
        if mtype == 6:
            img_url = network.normalize_bili_pic(str(obj.get("url") or ""))
            if img_url:
                images.append(img_url)
            label = str(obj.get("text") or "").strip()
            return (f"[表情 {label}]" if label else "[表情]"), images
        if mtype == 7:
            title = str(obj.get("title") or obj.get("text") or "").strip()
            bvid = str(obj.get("bvid") or "").strip()
            url = str(obj.get("url") or "").strip()
            if not url and bvid:
                url = f"https://www.bilibili.com/video/{bvid}"
            thumb = network.normalize_bili_pic(str(obj.get("thumb") or obj.get("cover") or ""))
            if thumb:
                images.append(thumb)
            parts = [p for p in (f"[分享] {title}" if title else "[分享卡片]", url) if p]
            return " ".join(parts), images
        # Rich card / system / notification / custom fallback
        title = str(obj.get("title") or "").strip()
        body = str(obj.get("content") or obj.get("text") or obj.get("summary") or "").strip()
        url = str(obj.get("url") or obj.get("jump_uri") or "").strip()
        parts = [p for p in (title, body, url) if p]
        if parts:
            return " ".join(parts), images
    return text_raw or f"[消息类型 {mtype}]", images


def fetch_pm_sessions(
    *,
    session_type: int = 4,
    size: int = 30,
    end_ts: int = 0,
    unfollow_fold: int = 0,
    group_fold: int = 0,
) -> dict:
    """Strictly read-only GET /session_svr/v1/session_svr/get_sessions (never calls update_ack)."""
    ck = _require_logged_in_cookie("读取私信列表")
    params = {
        "session_type": int(session_type),
        "group_fold": int(group_fold),
        "unfollow_fold": int(unfollow_fold),
        "sort_rule": 2,
        "size": max(1, min(100, int(size))),
        "build": 0,
        "mobi_app": "web",
    }
    if end_ts and int(end_ts) > 0:
        params["end_ts"] = int(end_ts)
    url = f"https://api.vc.bilibili.com/session_svr/v1/session_svr/get_sessions?{urllib.parse.urlencode(params)}"
    resp = network.bili_get_json(url, cookie=ck, referer="https://message.bilibili.com/", timeout=12.0)
    if resp.get("code") == -101:
        raise RuntimeError("B 站登录状态已过期，请重新扫码登录")
    _check_bili_code(resp, "读取私信会话列表")
    return resp.get("data") or {}


def fetch_pm_session_msgs(
    talker_id: int,
    *,
    session_type: int = 1,
    size: int = 20,
    begin_seqno: int = 0,
) -> dict:
    """Strictly read-only GET /svr_sync/v1/svr_sync/fetch_session_msgs (does NOT mark messages as read)."""
    ck = _require_logged_in_cookie("读取私信记录")
    params = {
        "talker_id": int(talker_id),
        "session_type": int(session_type),
        "size": max(1, min(50, int(size))),
        "sender_device_id": 1,
        "build": 0,
        "mobi_app": "web",
    }
    if begin_seqno and int(begin_seqno) > 0:
        params["begin_seqno"] = int(begin_seqno)
    url = f"https://api.vc.bilibili.com/svr_sync/v1/svr_sync/fetch_session_msgs?{urllib.parse.urlencode(params)}"
    resp = network.bili_get_json(url, cookie=ck, referer="https://message.bilibili.com/", timeout=12.0)
    if resp.get("code") == -101:
        raise RuntimeError("B 站登录状态已过期，请重新扫码登录")
    _check_bili_code(resp, f"读取与 {talker_id} 的私信记录")
    return resp.get("data") or {}


def fetch_user_cards_batch(uids: list[int]) -> dict[int, dict]:
    """Batch-fetch basic profile (name, face, level, official) via api.vc.bilibili.com/account/v1/user/cards."""
    clean = []
    seen = set()
    for u in uids:
        try:
            uid = int(u)
        except Exception:
            continue
        if uid > 0 and uid not in seen:
            seen.add(uid)
            clean.append(uid)
    if not clean:
        return {}
    ck = _logged_in_cookie() or _guest_or_user_cookie()
    out: dict[int, dict] = {}
    for i in range(0, len(clean), 50):
        chunk = clean[i:i + 50]
        url = f"https://api.vc.bilibili.com/account/v1/user/cards?uids={','.join(str(x) for x in chunk)}"
        try:
            resp = network.bili_get_json(url, cookie=ck, referer="https://message.bilibili.com/", timeout=10.0)
            if resp.get("code") != 0:
                continue
            for item in (resp.get("data") or []):
                mid = int(item.get("mid") or 0)
                if not mid:
                    continue
                lvl_obj = item.get("level_info") or {}
                off_obj = item.get("official_verify") or item.get("Official") or {}
                out[mid] = {
                    "uid": mid,
                    "name": str(item.get("name") or ""),
                    "face": network.normalize_bili_pic(str(item.get("face") or "")),
                    "level": int(lvl_obj.get("current_level") or item.get("level") or 0),
                    "official_type": int(off_obj.get("type") if off_obj.get("type") is not None else -1),
                    "official_title": str(off_obj.get("desc") or off_obj.get("title") or ""),
                }
        except Exception:
            continue
    return out


def fetch_user_card_detail(mid: int) -> dict:
    """Single-user card: follower count, level, official verification, and whether I follow them."""
    ck = _logged_in_cookie() or ""
    url = f"https://api.bilibili.com/x/web-interface/card?mid={int(mid)}"
    resp = network.bili_get_json(url, cookie=ck, referer="https://space.bilibili.com/", timeout=10.0)
    _check_bili_code(resp, f"获取用户名片({mid})")
    data = resp.get("data") or {}
    card = data.get("card") or {}
    lvl = (card.get("level_info") or {}).get("current_level") or 0
    off = card.get("Official") or card.get("official_verify") or {}
    return {
        "uid": int(mid),
        "name": str(card.get("name") or ""),
        "face": network.normalize_bili_pic(str(card.get("face") or "")),
        "followers": int(data.get("follower") if data.get("follower") is not None else (card.get("fans") or 0)),
        "following": bool(data.get("following")),
        "level": int(lvl or 0),
        "official_type": int(off.get("type") if off.get("type") is not None else -1),
        "official_title": str(off.get("title") or off.get("desc") or ""),
    }


def fetch_user_relation(mid: int) -> dict:
    """Fetch bilateral follow relationship (relation & be_relation) for logged-in user vs mid."""
    ck = _require_logged_in_cookie("查询关注关系")
    try:
        resp = _get_wbi_json(
            "https://api.bilibili.com/x/space/wbi/acc/relation",
            {"mid": int(mid)},
            cookie=ck,
            referer=f"https://space.bilibili.com/{int(mid)}",
        )
    except Exception:
        resp = network.bili_get_json(
            f"https://api.bilibili.com/x/space/acc/relation?mid={int(mid)}",
            cookie=ck,
            referer=f"https://space.bilibili.com/{int(mid)}",
            timeout=10.0,
        )
    if resp.get("code") == -101:
        raise RuntimeError("B 站登录状态已过期，请重新扫码登录")
    _check_bili_code(resp, f"查询与 {mid} 的关注关系")
    data = resp.get("data") or {}
    rel = data.get("relation") or {}
    be_rel = data.get("be_relation") or {}
    return {
        "uid": int(mid),
        "relation_attr": int(rel.get("attribute") or 0),
        "be_relation_attr": int(be_rel.get("attribute") or 0),
    }
