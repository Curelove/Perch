"""Multi-target incremental scanner (video / dynamic / article / pages / season),
smart annealing schedule, anti-risk circuit breaker, and public/private fav folder sync.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import random
import threading
import time

from perch import auth, bili_api, clues, db, network

_COOLDOWN_LOCK = threading.Lock()
_COOLDOWN_STATE = {
    "until_ts": 0,
    "consecutive_hits": 0,
    "last_reason": "",
}


def _fp(*parts: object) -> str:
    raw = "|".join(str(p) for p in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def get_cooldown_state() -> dict:
    now = db.now_ts()
    with _COOLDOWN_LOCK:
        until = int(_COOLDOWN_STATE["until_ts"])
        active = until > now
        return {
            "active": active,
            "until_ts": until if active else 0,
            "remaining_sec": max(0, until - now) if active else 0,
            "consecutive_hits": int(_COOLDOWN_STATE["consecutive_hits"]) if active else 0,
            "reason": str(_COOLDOWN_STATE["last_reason"]) if active else "",
        }


def _record_rate_limit(reason: str) -> None:
    now = db.now_ts()
    with _COOLDOWN_LOCK:
        hits = int(_COOLDOWN_STATE["consecutive_hits"]) + 1
        _COOLDOWN_STATE["consecutive_hits"] = hits
        # Exponential backoff: 15m -> 30m -> 60m
        mins = min(60, 15 * (2 ** (hits - 1)))
        _COOLDOWN_STATE["until_ts"] = now + mins * 60
        _COOLDOWN_STATE["last_reason"] = reason


def _clear_rate_limit() -> None:
    with _COOLDOWN_LOCK:
        _COOLDOWN_STATE["until_ts"] = 0
        _COOLDOWN_STATE["consecutive_hits"] = 0
        _COOLDOWN_STATE["last_reason"] = ""


def compute_next_check_at(
    *,
    now: int,
    created_at: int,
    last_signal_at: int,
    base_interval_min: int,
    smart_backoff: bool,
) -> int:
    """Smart annealing interval with ±15% jitter to protect large watchlists from rate limits."""
    base_min = max(5, int(base_interval_min or 20))
    eff_min = base_min
    if smart_backoff:
        ref_ts = max(int(created_at or 0), int(last_signal_at or 0))
        quiet_hours = max(0.0, (now - ref_ts) / 3600.0) if ref_ts > 0 else 0.0
        if quiet_hours <= 48:
            eff_min = base_min
        elif quiet_hours <= 24 * 7:
            eff_min = min(60, base_min * 2)
        elif quiet_hours <= 24 * 30:
            eff_min = min(180, base_min * 4)
        else:
            eff_min = min(360, base_min * 12)
    jitter = random.uniform(0.85, 1.15)
    return now + max(180, int(eff_min * 60 * jitter))


def _format_pinned_list(resp_data: dict) -> list[dict]:
    top_objs: list[dict] = []
    upper_top = (resp_data.get("upper") or {}).get("top")
    if isinstance(upper_top, dict) and upper_top.get("rpid"):
        top_objs.append(upper_top)
    for tr in (resp_data.get("top_replies") or []):
        if isinstance(tr, dict) and tr.get("rpid") and not any(x.get("rpid") == tr.get("rpid") for x in top_objs):
            top_objs.append(tr)

    out: list[dict] = []
    for tr in top_objs:
        msg = str(((tr.get("content") or {}).get("message")) or "").strip()
        extra_urls = bili_api.extract_comment_jump_urls(tr)
        images = bili_api.extract_comment_pictures(tr)
        member = tr.get("member") or {}
        out.append({
            "rpid": int(tr.get("rpid") or 0),
            "author": str(member.get("uname") or ""),
            "mid": int(member.get("mid") or 0),
            "ctime": int(tr.get("ctime") or 0),
            "like": int(tr.get("like") or 0),
            "message": msg,
            "extra_urls": extra_urls,
            "images": images,
        })
    return out


def _extract_pages_summary(view_data: dict) -> list[dict]:
    out = []
    for p in (view_data.get("pages") or []):
        out.append({
            "page": int(p.get("page") or 0),
            "cid": int(p.get("cid") or 0),
            "part": str(p.get("part") or "").strip(),
        })
    return out


def _extract_season_summary(view_data: dict) -> dict:
    season = view_data.get("ugc_season")
    if not isinstance(season, dict):
        return {}
    episodes = []
    for sec in (season.get("sections") or []):
        for ep in (sec.get("episodes") or []):
            bv = str(ep.get("bvid") or "").strip()
            if bv:
                episodes.append({
                    "bvid": bv,
                    "title": str(ep.get("title") or "").strip(),
                })
    return {
        "id": int(season.get("id") or 0),
        "title": str(season.get("title") or "").strip(),
        "episodes": episodes,
    }


def _notify_status_for_signal(
    channel: str,
    priority: str,
    is_baseline: bool,
    target: dict,
    settings: dict,
) -> str:
    if is_baseline:
        return "baseline"
    if target.get("up_only") and channel == "community_clue":
        return "skip"
    if channel == "up_dynamic" and not settings.get("notify_up_dynamics", True):
        return "skip"
    if channel == "community_clue":
        if settings.get("notify_community_links", True) and priority in ("high", "medium"):
            return "pending"
        return "skip"
    if priority == "high":
        return "pending"
    if priority == "medium" and channel == "up_dynamic":
        return "pending"
    return "skip"


def add_target(
    raw_input: str,
    *,
    watch_note: str = "",
    preset_id: str = "",
    source_type: str = "manual",
    source_fav_id: str = "",
    source_fav_name: str = "",
    scan_now: bool = True,
    db_path: Path | None = None,
) -> dict:
    """Add a Bilibili video, dynamic, or article into Perch watchlist."""
    db.init_db(db_path)
    resolved = bili_api.resolve_target(raw_input)
    tkey = resolved["target_key"]
    ttype = resolved["target_type"]
    now = db.now_ts()

    conn = db.get_conn(db_path)
    try:
        existing = conn.execute("SELECT * FROM targets WHERE target_key = ?", (tkey,)).fetchone()
        if existing:
            new_note = watch_note.strip() if watch_note.strip() else existing["watch_note"]
            new_status = "watching" if source_type == "manual" else existing["status"]
            conn.execute(
                "UPDATE targets SET watch_note = ?, status = ?, updated_at = ? WHERE target_key = ?",
                (new_note, new_status, now, tkey),
            )
            conn.commit()
            already_existed = True
        else:
            bvid = ""
            oid = ""
            comment_type = 1
            title = ""
            author = ""
            author_mid = 0
            cover_url = ""
            jump_url = ""
            pubdate = 0
            description = ""
            stat_clean: dict = {}
            pages_init: list = []
            season_init: dict = {}

            if ttype == "video":
                bvid = resolved["bvid"]
                vd = bili_api.fetch_video_view(bvid=bvid)
                oid = str(int(vd.get("aid") or 0))
                comment_type = 1
                owner = vd.get("owner") or {}
                stat = vd.get("stat") or {}
                title = str(vd.get("title") or "")
                author = str(owner.get("name") or "")
                author_mid = int(owner.get("mid") or 0)
                cover_url = network.normalize_bili_pic(str(vd.get("pic") or ""))
                jump_url = f"https://www.bilibili.com/video/{bvid}"
                pubdate = int(vd.get("pubdate") or 0)
                description = str(vd.get("desc") or "").strip()
                stat_clean = {
                    "view": int(stat.get("view") or 0),
                    "reply": int(stat.get("reply") or 0),
                    "like": int(stat.get("like") or 0),
                    "favorite": int(stat.get("favorite") or 0),
                }
                pages_init = _extract_pages_summary(vd)
                season_init = _extract_season_summary(vd)

            elif ttype == "dynamic":
                did = resolved["dynamic_id"]
                item = bili_api.fetch_dynamic_detail(did)
                parsed = bili_api.parse_dynamic_item(item)
                if not parsed:
                    raise RuntimeError("解析动态内容失败")
                oid = parsed["comment_id_str"] or did
                comment_type = int(parsed["comment_type"] or 17)
                raw_t = parsed["title"] or parsed["body"].replace("\n", " ").strip()
                title = (raw_t[:54] + "…") if len(raw_t) > 55 else (raw_t or f"动态 {did}")
                author = parsed["author"]
                author_mid = parsed["author_mid"]
                cover_url = parsed["images"][0] if parsed["images"] else ""
                jump_url = parsed["jump_url"]
                pubdate = parsed["pub_ts"]
                description = parsed["body"]

            elif ttype == "article":
                cvid = int(resolved["cvid"])
                info = bili_api.fetch_article_info(cvid)
                oid = str(cvid)
                comment_type = 12
                title = str(info.get("title") or f"专栏 cv{cvid}")
                author = str(info.get("author_name") or "")
                author_mid = int(info.get("mid") or 0)
                cover_url = network.normalize_bili_pic(str(info.get("banner_url") or ""))
                jump_url = f"https://www.bilibili.com/read/cv{cvid}"
                stats = info.get("stats") or {}
                stat_clean = {
                    "view": int(stats.get("view") or 0),
                    "reply": int(stats.get("reply") or 0),
                    "like": int(stats.get("like") or 0),
                    "favorite": int(stats.get("favorite") or 0),
                }

            conn.execute(
                """
                INSERT INTO targets (
                    target_key, target_type, bvid, oid, comment_type, title, author, author_mid,
                    cover_url, jump_url, pubdate, description, stat_json, pinned_json, pages_json,
                    season_json, watch_note, preset_id, source_type, source_fav_id, source_fav_name,
                    status, monitor_up_dynamics, baseline_done, created_at, updated_at, next_check_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?, ?, 'watching', 1, 0, ?, ?, ?)
                """,
                (
                    tkey,
                    ttype,
                    bvid,
                    oid,
                    comment_type,
                    title,
                    author,
                    author_mid,
                    cover_url,
                    jump_url,
                    pubdate,
                    description,
                    json.dumps(stat_clean, ensure_ascii=False),
                    json.dumps(pages_init, ensure_ascii=False),
                    json.dumps(season_init, ensure_ascii=False),
                    watch_note.strip(),
                    preset_id.strip(),
                    source_type,
                    source_fav_id,
                    source_fav_name,
                    now,
                    now,
                    now,
                ),
            )
            conn.commit()
            already_existed = False
    finally:
        conn.close()

    scan_res = None
    if scan_now:
        scan_res = scan_target(tkey, db_path=db_path)

    return {
        "ok": True,
        "target_key": tkey,
        "target_type": ttype,
        "already_existed": already_existed,
        "scan": scan_res,
        "target": db.get_target_detail(tkey, db_path=db_path),
    }


def _scan_comment_area(
    *,
    target: dict,
    oid: str,
    comment_type: int,
    author_mid: int,
    author_name: str,
    base_jump_url: str,
    is_baseline: bool,
    keywords: list[str],
    settings: dict,
    db_path: Path | None,
    now: int,
) -> tuple[list[dict], list[dict], list[tuple[int, int, int]]]:
    """Scan pinned comments, time+hot comments, comment pictures, and targeted sub-replies."""
    tkey = target["target_key"]
    prev_pinned = target.get("pinned") or []
    deep_scan = bool(target.get("deep_scan"))
    up_only = bool(target.get("up_only"))

    ps_time = 30 if not deep_scan else 40
    time_data = bili_api.fetch_reply_main(oid, reply_type=comment_type, mode=2, ps=ps_time) if oid else {}
    time.sleep(0.18)
    hot_data = bili_api.fetch_reply_main(oid, reply_type=comment_type, mode=3, ps=20) if oid else {}

    pending_records: list[dict] = []

    # 1. Pinned comment Diff (added / changed / removed)
    pinned_now = _format_pinned_list(hot_data or time_data)
    if not pinned_now and time_data:
        pinned_now = _format_pinned_list(time_data)
    prev_pinned_sig = [(int(p.get("rpid") or 0), str(p.get("message") or "")) for p in prev_pinned]
    now_pinned_sig = [(p["rpid"], p["message"]) for p in pinned_now]

    for p in pinned_now:
        sig = (p["rpid"], p["message"])
        c = clues.extract_clues(
            p["message"],
            extra_urls=p["extra_urls"],
            keywords=keywords,
            has_images=bool(p["images"]),
        )
        ch = "pinned_added" if not prev_pinned else "pinned_changed"
        if is_baseline:
            pending_records.append({
                "target_key": tkey,
                "fingerprint": _fp(tkey, "pinned", p["rpid"], p["message"]),
                "channel": "pinned_added",
                "priority": "high",
                "is_baseline": True,
                "notify_status": "baseline",
                "author_name": p["author"] or author_name,
                "author_mid": p["mid"] or author_mid,
                "is_up": p["mid"] == author_mid,
                "title": "当前置顶评论",
                "content": p["message"],
                "clues": c,
                "images": p["images"],
                "jump_url": f"{base_jump_url}#reply{p['rpid']}",
                "source_ts": p["ctime"] or now,
            })
        elif sig not in prev_pinned_sig:
            old_pin_text = prev_pinned[0].get("message", "") if prev_pinned else ""
            prio = clues.classify_signal_priority(ch, True, c)
            pending_records.append({
                "target_key": tkey,
                "fingerprint": _fp(tkey, "pinned", p["rpid"], p["message"]),
                "channel": ch,
                "priority": prio,
                "is_baseline": False,
                "notify_status": _notify_status_for_signal(ch, prio, False, target, settings),
                "author_name": p["author"] or author_name,
                "author_mid": p["mid"] or author_mid,
                "is_up": p["mid"] == author_mid,
                "title": "UP 主新增置顶" if ch == "pinned_added" else "置顶评论已更新",
                "content": p["message"],
                "diff_before": old_pin_text,
                "diff_after": p["message"],
                "clues": c,
                "images": p["images"],
                "jump_url": f"{base_jump_url}#reply{p['rpid']}",
                "source_ts": p["ctime"] or now,
            })

    # Detect pinned comment removal / censoring (keep snapshot!)
    if not is_baseline and prev_pinned and not now_pinned_sig:
        old_text = prev_pinned[0].get("message", "")
        pending_records.append({
            "target_key": tkey,
            "fingerprint": _fp(tkey, "pinned_removed", prev_pinned[0].get("rpid"), old_text),
            "channel": "pinned_removed",
            "priority": "medium",
            "is_baseline": False,
            "notify_status": "skip",
            "author_name": author_name,
            "author_mid": author_mid,
            "is_up": True,
            "title": "原置顶评论已取消或被删除",
            "content": f"原置顶内容已备份：{old_text}",
            "diff_before": old_text,
            "diff_after": "",
            "clues": {},
            "images": [],
            "jump_url": base_jump_url,
            "source_ts": now,
        })

    # 2. Merge root comments (time + hot)
    merged_roots: dict[int, dict] = {}
    for src in ((time_data.get("replies") or []), (hot_data.get("replies") or [])):
        for r in src:
            rpid = int(r.get("rpid") or 0)
            if rpid and rpid not in merged_roots:
                merged_roots[rpid] = r

    conn = db.get_conn(db_path)
    try:
        cursor_rows = conn.execute(
            "SELECT root_rpid, last_rcount, up_replied FROM reply_cursors WHERE target_key = ?",
            (tkey,),
        ).fetchall()
        cursor_map = {
            int(cr["root_rpid"]): (int(cr["last_rcount"]), bool(cr["up_replied"]))
            for cr in cursor_rows
        }
    finally:
        conn.close()

    logged_session = auth.load_session()
    my_uid = int(logged_session.get("dedeuserid") or 0) if logged_session else 0

    cursor_updates: list[tuple[int, int, int]] = []
    sub_fetch_count = 0
    max_sub_fetches = 18 if deep_scan else 10

    for root_rpid, r in merged_roots.items():
        member = r.get("member") or {}
        r_mid = int(member.get("mid") or 0)
        r_uname = str(member.get("uname") or "")
        r_msg = str(((r.get("content") or {}).get("message")) or "").strip()
        r_urls = bili_api.extract_comment_jump_urls(r)
        r_imgs = bili_api.extract_comment_pictures(r)
        r_ctime = int(r.get("ctime") or now)
        rcount = int(r.get("rcount") or 0)
        up_replied = bool((r.get("up_action") or {}).get("reply"))

        prev_rcount, prev_up_replied = cursor_map.get(root_rpid, (-1, False))
        cursor_updates.append((root_rpid, rcount, 1 if up_replied else 0))

        r_clues = clues.extract_clues(r_msg, extra_urls=r_urls, keywords=keywords, has_images=bool(r_imgs))
        if author_mid and r_mid == author_mid:
            prio = clues.classify_signal_priority("up_comment", True, r_clues)
            pending_records.append({
                "target_key": tkey,
                "fingerprint": _fp(tkey, "reply", root_rpid),
                "channel": "up_comment",
                "priority": prio,
                "is_baseline": is_baseline,
                "notify_status": _notify_status_for_signal("up_comment", prio, is_baseline, target, settings),
                "author_name": r_uname or author_name,
                "author_mid": r_mid,
                "is_up": True,
                "title": "UP 主发表新评论",
                "content": r_msg,
                "clues": r_clues,
                "images": r_imgs,
                "jump_url": f"{base_jump_url}#reply{root_rpid}",
                "source_ts": r_ctime,
            })
        elif (not up_only) and r_clues["has_direct_resource"]:
            prio = clues.classify_signal_priority("community_clue", False, r_clues)
            pending_records.append({
                "target_key": tkey,
                "fingerprint": _fp(tkey, "reply", root_rpid),
                "channel": "community_clue",
                "priority": prio,
                "is_baseline": is_baseline,
                "notify_status": _notify_status_for_signal("community_clue", prio, is_baseline, target, settings),
                "author_name": r_uname,
                "author_mid": r_mid,
                "is_up": False,
                "title": "评论区出现链接",
                "content": r_msg,
                "clues": r_clues,
                "images": r_imgs,
                "jump_url": f"{base_jump_url}#reply{root_rpid}",
                "source_ts": r_ctime,
            })

        inline_subs = list(r.get("replies") or [])
        need_drill = False
        if rcount > 0:
            if up_replied and (prev_rcount < 0 or rcount > prev_rcount or not prev_up_replied):
                need_drill = True
            elif my_uid and r_mid == my_uid and (prev_rcount < 0 or rcount > prev_rcount):
                need_drill = True
            elif not is_baseline and prev_rcount >= 0 and rcount > prev_rcount and r_clues["has_actionable_hint"]:
                need_drill = True

        all_subs = inline_subs
        if need_drill and sub_fetch_count < max_sub_fetches and oid:
            fetched_subs = bili_api.fetch_sub_replies(
                oid,
                root_rpid,
                reply_type=comment_type,
                max_pages=4 if deep_scan else 3,
            )
            sub_fetch_count += 1
            sub_by_id = {int(x.get("rpid") or 0): x for x in inline_subs if x.get("rpid")}
            for x in fetched_subs:
                xid = int(x.get("rpid") or 0)
                if xid:
                    sub_by_id[xid] = x
            all_subs = list(sub_by_id.values())
            time.sleep(0.14)

        for sr in all_subs:
            srpid = int(sr.get("rpid") or 0)
            if not srpid:
                continue
            smember = sr.get("member") or {}
            smid = int(smember.get("mid") or 0)
            suname = str(smember.get("uname") or "")
            smsg = str(((sr.get("content") or {}).get("message")) or "").strip()
            surls = bili_api.extract_comment_jump_urls(sr)
            simgs = bili_api.extract_comment_pictures(sr)
            sctime = int(sr.get("ctime") or now)
            sclues = clues.extract_clues(smsg, extra_urls=surls, keywords=keywords, has_images=bool(simgs))

            if author_mid and smid == author_mid:
                prio = clues.classify_signal_priority("up_subreply", True, sclues)
                pending_records.append({
                    "target_key": tkey,
                    "fingerprint": _fp(tkey, "subreply", srpid),
                    "channel": "up_subreply",
                    "priority": prio,
                    "is_baseline": is_baseline,
                    "notify_status": _notify_status_for_signal("up_subreply", prio, is_baseline, target, settings),
                    "author_name": suname or author_name,
                    "author_mid": smid,
                    "is_up": True,
                    "title": f"UP 主回复 @{r_uname}" if r_uname else "UP 主在楼中楼回复",
                    "content": smsg,
                    "parent_author": r_uname,
                    "parent_content": r_msg[:260],
                    "clues": sclues,
                    "images": simgs,
                    "jump_url": f"{base_jump_url}#reply{root_rpid}",
                    "source_ts": sctime,
                })
            elif (not up_only) and sclues["has_direct_resource"]:
                prio = clues.classify_signal_priority("community_clue", False, sclues)
                pending_records.append({
                    "target_key": tkey,
                    "fingerprint": _fp(tkey, "subreply", srpid),
                    "channel": "community_clue",
                    "priority": prio,
                    "is_baseline": is_baseline,
                    "notify_status": _notify_status_for_signal("community_clue", prio, is_baseline, target, settings),
                    "author_name": suname,
                    "author_mid": smid,
                    "is_up": False,
                    "title": "楼中楼出现链接",
                    "content": smsg,
                    "parent_author": r_uname,
                    "parent_content": r_msg[:220],
                    "clues": sclues,
                    "images": simgs,
                    "jump_url": f"{base_jump_url}#reply{root_rpid}",
                    "source_ts": sctime,
                })

    return pending_records, pinned_now, cursor_updates


def scan_target(
    target_key: str,
    *,
    dynamic_cache: dict[int, list[dict]] | None = None,
    db_path: Path | None = None,
) -> dict:
    """Run incremental multi-channel scan on a video, dynamic, or article."""
    db.init_db(db_path)
    settings = db.get_settings(db_path)
    now = db.now_ts()

    conn = db.get_conn(db_path)
    try:
        trow = conn.execute("SELECT * FROM targets WHERE target_key = ?", (target_key,)).fetchone()
        if not trow:
            raise ValueError(f"未找到记录：{target_key}")
        prev = db.row_to_target(trow)
        is_baseline = not prev["baseline_done"]
    finally:
        conn.close()

    keywords = db.parse_keywords_for_target(prev, settings)
    ttype = prev["target_type"]
    new_signals_added = 0
    baseline_signals_added = 0
    error_msg = ""

    try:
        oid = str(prev.get("oid") or "")
        comment_type = int(prev.get("comment_type") or 1)
        author_mid = int(prev.get("author_mid") or 0)
        author_name = str(prev.get("author") or "")
        title = str(prev.get("title") or "")
        cover_url = str(prev.get("cover_url") or "")
        jump_url = str(prev.get("jump_url") or "")
        pubdate = int(prev.get("pubdate") or 0)
        old_desc = str(prev.get("description") or "").strip()
        new_desc = old_desc
        stat_clean = dict(prev.get("stat") or {})
        pages_now = list(prev.get("pages") or [])
        season_now = dict(prev.get("season") or {})

        pending_records: list[dict] = []

        if ttype == "video":
            bvid = prev["bvid"] or target_key
            vd = bili_api.fetch_video_view(bvid=bvid)
            oid = str(int(vd.get("aid") or oid or 0))
            comment_type = 1
            owner = vd.get("owner") or {}
            author_mid = int(owner.get("mid") or author_mid or 0)
            author_name = str(owner.get("name") or author_name or "")
            title = str(vd.get("title") or title or "")
            cover_url = network.normalize_bili_pic(str(vd.get("pic") or cover_url or ""))
            jump_url = f"https://www.bilibili.com/video/{bvid}"
            pubdate = int(vd.get("pubdate") or pubdate or 0)
            new_desc = str(vd.get("desc") or "").strip()
            st = vd.get("stat") or {}
            stat_clean = {
                "view": int(st.get("view") or 0),
                "reply": int(st.get("reply") or 0),
                "like": int(st.get("like") or 0),
                "favorite": int(st.get("favorite") or 0),
            }

            # Description diff
            if is_baseline:
                dc = clues.extract_clues(new_desc, keywords=keywords)
                if new_desc and dc["has_direct_resource"]:
                    pending_records.append({
                        "target_key": target_key,
                        "fingerprint": _fp(target_key, "desc_baseline", new_desc),
                        "channel": "desc_changed",
                        "priority": "high",
                        "is_baseline": True,
                        "notify_status": "baseline",
                        "author_name": author_name,
                        "author_mid": author_mid,
                        "is_up": True,
                        "title": "视频简介已有链接",
                        "content": new_desc,
                        "clues": dc,
                        "images": [],
                        "jump_url": jump_url,
                        "source_ts": pubdate or now,
                    })
            elif new_desc != old_desc:
                dc = clues.extract_clues(new_desc, keywords=keywords)
                prio = clues.classify_signal_priority("desc_changed", True, dc)
                pending_records.append({
                    "target_key": target_key,
                    "fingerprint": _fp(target_key, "desc_changed", new_desc),
                    "channel": "desc_changed",
                    "priority": prio,
                    "is_baseline": False,
                    "notify_status": _notify_status_for_signal("desc_changed", prio, False, prev, settings),
                    "author_name": author_name,
                    "author_mid": author_mid,
                    "is_up": True,
                    "title": "UP 主修改了简介",
                    "content": new_desc or "（简介已清空）",
                    "diff_before": old_desc,
                    "diff_after": new_desc,
                    "clues": dc,
                    "images": [],
                    "jump_url": jump_url,
                    "source_ts": now,
                })

            # Multi-part (分P) added diff
            pages_now = _extract_pages_summary(vd)
            prev_cids = {int(p.get("cid") or 0) for p in (prev.get("pages") or []) if p.get("cid")}
            if not is_baseline and prev_cids:
                added_parts = [p for p in pages_now if p["cid"] and p["cid"] not in prev_cids]
                for ap in added_parts:
                    prio = "high"
                    pending_records.append({
                        "target_key": target_key,
                        "fingerprint": _fp(target_key, "page_added", ap["cid"]),
                        "channel": "pages_added",
                        "priority": prio,
                        "is_baseline": False,
                        "notify_status": _notify_status_for_signal("pages_added", prio, False, prev, settings),
                        "author_name": author_name,
                        "author_mid": author_mid,
                        "is_up": True,
                        "title": f"视频新增分 P：P{ap['page']}",
                        "content": ap["part"] or f"新增第 {ap['page']} P",
                        "clues": {},
                        "images": [],
                        "jump_url": f"{jump_url}?p={ap['page']}",
                        "source_ts": now,
                    })

            # Collection / Season (合集) new episode diff
            season_now = _extract_season_summary(vd)
            prev_eps = {e.get("bvid") for e in ((prev.get("season") or {}).get("episodes") or []) if e.get("bvid")}
            if not is_baseline and prev_eps and season_now.get("episodes"):
                added_eps = [e for e in season_now["episodes"] if e["bvid"] not in prev_eps]
                for ep in added_eps:
                    ep_url = f"https://www.bilibili.com/video/{ep['bvid']}"
                    prio = "high"
                    pending_records.append({
                        "target_key": target_key,
                        "fingerprint": _fp(target_key, "season_added", ep["bvid"]),
                        "channel": "season_added",
                        "priority": prio,
                        "is_baseline": False,
                        "notify_status": _notify_status_for_signal("season_added", prio, False, prev, settings),
                        "author_name": author_name,
                        "author_mid": author_mid,
                        "is_up": True,
                        "title": f"所在合集「{season_now.get('title') or '合集'}」更新了新集",
                        "content": ep["title"] or ep["bvid"],
                        "clues": clues.extract_clues(ep["title"], extra_urls=[ep_url], keywords=keywords),
                        "images": [],
                        "jump_url": ep_url,
                        "source_ts": now,
                    })

        elif ttype == "dynamic":
            did = target_key.split(":", 1)[-1]
            item = bili_api.fetch_dynamic_detail(did)
            parsed = bili_api.parse_dynamic_item(item)
            if parsed:
                oid = parsed["comment_id_str"] or oid or did
                comment_type = int(parsed["comment_type"] or comment_type or 17)
                author_name = parsed["author"] or author_name
                author_mid = parsed["author_mid"] or author_mid
                new_desc = parsed["body"]
                jump_url = parsed["jump_url"] or jump_url
                pubdate = parsed["pub_ts"] or pubdate
                if not is_baseline and new_desc != old_desc:
                    dc = clues.extract_clues(new_desc, extra_urls=parsed["extra_urls"], keywords=keywords)
                    prio = clues.classify_signal_priority("desc_changed", True, dc)
                    pending_records.append({
                        "target_key": target_key,
                        "fingerprint": _fp(target_key, "dyn_body_changed", new_desc),
                        "channel": "desc_changed",
                        "priority": prio,
                        "is_baseline": False,
                        "notify_status": _notify_status_for_signal("desc_changed", prio, False, prev, settings),
                        "author_name": author_name,
                        "author_mid": author_mid,
                        "is_up": True,
                        "title": "UP 主编辑了动态正文",
                        "content": new_desc,
                        "diff_before": old_desc,
                        "diff_after": new_desc,
                        "clues": dc,
                        "images": parsed["images"],
                        "jump_url": jump_url,
                        "source_ts": now,
                    })

        elif ttype == "article":
            cvid = int(target_key[2:])
            info = bili_api.fetch_article_info(cvid)
            oid = str(cvid)
            comment_type = 12
            title = str(info.get("title") or title)
            author_name = str(info.get("author_name") or author_name)
            author_mid = int(info.get("mid") or author_mid)
            stats = info.get("stats") or {}
            stat_clean = {
                "view": int(stats.get("view") or 0),
                "reply": int(stats.get("reply") or 0),
                "like": int(stats.get("like") or 0),
                "favorite": int(stats.get("favorite") or 0),
            }

        # Comment area (common to video, dynamic, article)
        comment_records, pinned_now, cursor_updates = _scan_comment_area(
            target=prev,
            oid=oid,
            comment_type=comment_type,
            author_mid=author_mid,
            author_name=author_name,
            base_jump_url=jump_url,
            is_baseline=is_baseline,
            keywords=keywords,
            settings=settings,
            db_path=db_path,
            now=now,
        )
        pending_records.extend(comment_records)

        # UP space dynamics
        if prev.get("monitor_up_dynamics", True) and author_mid:
            if dynamic_cache is not None and author_mid in dynamic_cache:
                dyns = dynamic_cache[author_mid]
            else:
                dyns = bili_api.fetch_up_dynamics(author_mid)
                if dynamic_cache is not None:
                    dynamic_cache[author_mid] = dyns

            min_pub_ts = max(0, pubdate - 3600) if pubdate else 0
            for dyn in dyns:
                if ttype == "video" and dyn.get("archive_bvid") == (prev.get("bvid") or target_key):
                    continue
                if ttype == "dynamic" and dyn["id"] == target_key.split(":", 1)[-1]:
                    continue
                if min_pub_ts and dyn["pub_ts"] and dyn["pub_ts"] < min_pub_ts:
                    continue
                d_clues = clues.extract_clues(
                    f"{dyn['title']}\n{dyn['body']}",
                    extra_urls=dyn["extra_urls"],
                    keywords=keywords,
                    has_images=bool(dyn["images"]),
                )
                prio = clues.classify_signal_priority("up_dynamic", True, d_clues)
                pending_records.append({
                    "target_key": target_key,
                    "fingerprint": _fp(target_key, "up_dynamic", dyn["id"]),
                    "channel": "up_dynamic",
                    "priority": prio,
                    "is_baseline": is_baseline,
                    "notify_status": _notify_status_for_signal("up_dynamic", prio, is_baseline, prev, settings),
                    "author_name": dyn["author"] or author_name,
                    "author_mid": author_mid,
                    "is_up": True,
                    "title": f"UP 主发布{dyn['kind']}" + (f"：《{dyn['title']}》" if dyn["title"] else ""),
                    "content": dyn["body"][:800],
                    "clues": d_clues,
                    "images": dyn["images"],
                    "jump_url": dyn["jump_url"],
                    "source_ts": dyn["pub_ts"] or now,
                })

        _clear_rate_limit()

        conn = db.get_conn(db_path)
        try:
            max_new_ts = int(prev.get("last_signal_at") or 0)
            for rec in pending_records:
                row_id = db.insert_signal_if_new(conn, rec)
                if row_id > 0:
                    if rec["is_baseline"]:
                        baseline_signals_added += 1
                    else:
                        new_signals_added += 1
                        max_new_ts = max(max_new_ts, int(rec.get("source_ts") or now))
                    if is_baseline:
                        max_new_ts = max(max_new_ts, int(rec.get("source_ts") or 0))

            for rpid_u, rcount_u, up_rep_u in cursor_updates:
                conn.execute(
                    """
                    INSERT INTO reply_cursors(target_key, root_rpid, last_rcount, up_replied, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(target_key, root_rpid) DO UPDATE SET
                        last_rcount = excluded.last_rcount,
                        up_replied = excluded.up_replied,
                        updated_at = excluded.updated_at
                    """,
                    (target_key, rpid_u, rcount_u, up_rep_u, now),
                )

            next_at = compute_next_check_at(
                now=now,
                created_at=int(prev.get("created_at") or now),
                last_signal_at=max_new_ts,
                base_interval_min=int(settings.get("poll_interval_min") or 20),
                smart_backoff=bool(settings.get("smart_backoff", True)),
            )

            conn.execute(
                """
                UPDATE targets SET
                    oid = ?, comment_type = ?, title = ?, author = ?, author_mid = ?,
                    cover_url = ?, jump_url = ?, pubdate = ?, description = ?,
                    stat_json = ?, pinned_json = ?, pages_json = ?, season_json = ?,
                    baseline_done = 1, updated_at = ?, last_checked_at = ?,
                    next_check_at = ?, last_signal_at = ?, last_error = ''
                WHERE target_key = ?
                """,
                (
                    oid,
                    comment_type,
                    title,
                    author_name,
                    author_mid,
                    cover_url,
                    jump_url,
                    pubdate,
                    new_desc,
                    json.dumps(stat_clean, ensure_ascii=False),
                    json.dumps(pinned_now, ensure_ascii=False),
                    json.dumps(pages_now, ensure_ascii=False),
                    json.dumps(season_now, ensure_ascii=False),
                    now,
                    now,
                    next_at,
                    max_new_ts,
                    target_key,
                ),
            )
            conn.commit()
        finally:
            conn.close()

    except network.RateLimitError as exc:
        error_msg = str(exc)
        _record_rate_limit(error_msg)
        conn = db.get_conn(db_path)
        try:
            conn.execute(
                "UPDATE targets SET last_checked_at = ?, last_error = ?, updated_at = ? WHERE target_key = ?",
                (now, error_msg[:500], now, target_key),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        error_msg = str(exc)
        conn = db.get_conn(db_path)
        try:
            conn.execute(
                "UPDATE targets SET last_checked_at = ?, last_error = ?, updated_at = ? WHERE target_key = ?",
                (now, error_msg[:500], now, target_key),
            )
            conn.commit()
        finally:
            conn.close()

    return {
        "ok": not bool(error_msg),
        "target_key": target_key,
        "is_baseline": is_baseline,
        "new_signals": new_signals_added,
        "baseline_signals": baseline_signals_added,
        "error": error_msg,
    }


# ===== Public / Private Fav Folders =====

def add_fav_folder_by_media_id(media_id: str, db_path: Path | None = None) -> list[dict]:
    """Bind a single public (or authorized private) fav folder directly by media_id/fid."""
    db.init_db(db_path)
    meta = bili_api.fetch_fav_folder_meta(media_id, prefer_auth=True)
    conn = db.get_conn(db_path)
    try:
        conn.execute(
            """
            INSERT INTO fav_folders(media_id, owner_uid, owner_name, title, media_count, is_public, enabled, last_synced_at, last_error)
            VALUES (?, ?, ?, ?, ?, ?, 0, 0, '')
            ON CONFLICT(media_id) DO UPDATE SET
                owner_uid = excluded.owner_uid,
                owner_name = CASE WHEN excluded.owner_name != '' THEN excluded.owner_name ELSE fav_folders.owner_name END,
                title = excluded.title,
                media_count = excluded.media_count,
                is_public = excluded.is_public
            """,
            (
                meta["media_id"],
                meta["owner_uid"],
                meta["owner_name"],
                meta["title"],
                meta["media_count"],
                1 if meta["is_public"] else 0,
            ),
        )
        conn.commit()
        rows = conn.execute(
            "SELECT * FROM fav_folders ORDER BY enabled DESC, media_count DESC, title ASC"
        ).fetchall()
        return [
            {
                "media_id": r["media_id"],
                "owner_uid": int(r["owner_uid"]),
                "owner_name": r["owner_name"],
                "title": r["title"],
                "media_count": int(r["media_count"]),
                "is_public": bool(r["is_public"]),
                "enabled": bool(r["enabled"]),
                "last_synced_at": int(r["last_synced_at"]),
                "last_error": r["last_error"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def lookup_fav_folders_for_uid(uid: int, owner_name: str = "", db_path: Path | None = None) -> list[dict]:
    """Fetch public (and private if logged in as uid) fav folders and store them in fav_folders."""
    db.init_db(db_path)
    remote = bili_api.fetch_user_fav_folders(uid, prefer_auth=True)
    db.update_settings({"fav_lookup_uid": str(uid), "fav_lookup_name": owner_name}, db_path=db_path)

    conn = db.get_conn(db_path)
    try:
        for f in remote:
            conn.execute(
                """
                INSERT INTO fav_folders(media_id, owner_uid, owner_name, title, media_count, is_public, enabled, last_synced_at, last_error)
                VALUES (?, ?, ?, ?, ?, ?, 0, 0, '')
                ON CONFLICT(media_id) DO UPDATE SET
                    owner_uid = excluded.owner_uid,
                    owner_name = CASE WHEN excluded.owner_name != '' THEN excluded.owner_name ELSE fav_folders.owner_name END,
                    title = excluded.title,
                    media_count = excluded.media_count,
                    is_public = excluded.is_public
                """,
                (f["media_id"], int(uid), owner_name, f["title"], f["media_count"], 1 if f["is_public"] else 0),
            )
        conn.commit()
        rows = conn.execute(
            "SELECT * FROM fav_folders ORDER BY enabled DESC, media_count DESC, title ASC"
        ).fetchall()
        return [
            {
                "media_id": r["media_id"],
                "owner_uid": int(r["owner_uid"]),
                "owner_name": r["owner_name"],
                "title": r["title"],
                "media_count": int(r["media_count"]),
                "is_public": bool(r["is_public"]),
                "enabled": bool(r["enabled"]),
                "last_synced_at": int(r["last_synced_at"]),
                "last_error": r["last_error"],
            }
            for r in rows
        ]
    finally:
        conn.close()


def sync_enabled_fav_folders(db_path: Path | None = None) -> dict:
    db.init_db(db_path)
    settings = db.get_settings(db_path)
    conn = db.get_conn(db_path)
    try:
        enabled_rows = conn.execute("SELECT * FROM fav_folders WHERE enabled = 1").fetchall()
    finally:
        conn.close()

    added_keys: list[str] = []
    paused_keys: list[str] = []
    errors: list[str] = []
    now = db.now_ts()

    for frow in enabled_rows:
        fid = str(frow["media_id"])
        ftitle = str(frow["title"])
        try:
            medias = bili_api.fetch_fav_folder_videos(fid, max_items=30, prefer_auth=True)
            live_bvids = {m["bvid"] for m in medias}

            conn = db.get_conn(db_path)
            try:
                existing_rows = conn.execute(
                    "SELECT target_key, source_type, source_fav_id, status FROM targets"
                ).fetchall()
                existing_map = {r["target_key"]: dict(r) for r in existing_rows}
            finally:
                conn.close()

            for m in medias:
                bv = m["bvid"]
                if bv not in existing_map:
                    res = add_target(
                        bv,
                        watch_note=f"来自收藏夹「{ftitle}」",
                        source_type="fav",
                        source_fav_id=fid,
                        source_fav_name=ftitle,
                        scan_now=True,
                        db_path=db_path,
                    )
                    if res.get("ok"):
                        added_keys.append(bv)
                    time.sleep(0.3)

            if settings.get("fav_auto_pause_removed", False):
                conn = db.get_conn(db_path)
                try:
                    for tk, info in existing_map.items():
                        if (
                            info["source_type"] == "fav"
                            and info["source_fav_id"] == fid
                            and info["status"] == "watching"
                            and tk not in live_bvids
                        ):
                            conn.execute(
                                "UPDATE targets SET status = 'paused', updated_at = ? WHERE target_key = ?",
                                (now, tk),
                            )
                            paused_keys.append(tk)
                    conn.commit()
                finally:
                    conn.close()

            conn = db.get_conn(db_path)
            try:
                conn.execute(
                    "UPDATE fav_folders SET last_synced_at = ?, last_error = '', media_count = ? WHERE media_id = ?",
                    (now, len(medias), fid),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:
            err = str(exc)
            errors.append(f"{ftitle}: {err}")
            conn = db.get_conn(db_path)
            try:
                conn.execute("UPDATE fav_folders SET last_error = ? WHERE media_id = ?", (err[:400], fid))
                conn.commit()
            finally:
                conn.close()

    return {
        "ok": len(errors) == 0,
        "synced_folders": len(enabled_rows),
        "added_keys": added_keys,
        "paused_keys": paused_keys,
        "errors": errors,
    }


def poll_all_watching(
    *,
    trigger: str = "manual",
    only_due: bool = False,
    sync_favs: bool = True,
    db_path: Path | None = None,
) -> dict:
    """Batch poll watching targets respecting active hours, annealing next_check_at, and rate-limit cooldown."""
    db.init_db(db_path)
    settings = db.get_settings(db_path)
    now = db.now_ts()

    cd = get_cooldown_state()
    if only_due and cd["active"]:
        return {
            "ok": True,
            "skipped": "cooldown",
            "cooldown": cd,
            "checked": 0,
            "new_signals": 0,
        }

    if only_due:
        if settings.get("scheduler_paused"):
            return {"ok": True, "skipped": "paused", "checked": 0, "new_signals": 0}
        hour = time.localtime(now).tm_hour
        h_start = int(settings.get("active_hour_start", 8))
        h_end = int(settings.get("active_hour_end", 23))
        in_window = (h_start <= hour <= h_end) if h_start <= h_end else (hour >= h_start or hour <= h_end)
        if not in_window:
            return {"ok": True, "skipped": "outside_active_hours", "checked": 0, "new_signals": 0}

    fav_res = sync_enabled_fav_folders(db_path=db_path) if sync_favs else {"added_keys": [], "errors": []}

    conn = db.get_conn(db_path)
    try:
        rows = conn.execute(
            "SELECT target_key, last_checked_at, next_check_at FROM targets WHERE status = 'watching' ORDER BY last_checked_at ASC"
        ).fetchall()
    finally:
        conn.close()

    interval_sec = max(5, int(settings.get("poll_interval_min", 20))) * 60
    due_keys: list[str] = []
    for r in rows:
        if not only_due:
            due_keys.append(r["target_key"])
        else:
            nxt = int(r["next_check_at"] or 0)
            last_chk = int(r["last_checked_at"] or 0)
            if (nxt > 0 and now >= nxt) or (nxt == 0 and now - last_chk >= interval_sec - 30):
                due_keys.append(r["target_key"])

    if not due_keys:
        return {
            "ok": True,
            "skipped": "none_due",
            "checked": 0,
            "new_signals": 0,
            "fav_sync": fav_res,
        }

    dynamic_cache: dict[int, list[dict]] = {}
    total_new = 0
    results: list[dict] = []
    for tk in due_keys:
        if only_due and get_cooldown_state()["active"]:
            break
        res = scan_target(tk, dynamic_cache=dynamic_cache, db_path=db_path)
        results.append(res)
        total_new += int(res.get("new_signals") or 0)
        time.sleep(random.uniform(0.35, 0.75))

    conn = db.get_conn(db_path)
    try:
        err_list = [f"{x['target_key']}: {x['error']}" for x in results if not x.get("ok")]
        conn.execute(
            """
            INSERT INTO poll_runs(started_at, finished_at, trigger, checked_count, new_signals, notified_count, error)
            VALUES (?, ?, ?, ?, ?, 0, ?)
            """,
            (now, db.now_ts(), trigger, len(results), total_new, "; ".join(err_list)[:500]),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "ok": True,
        "checked": len(results),
        "new_signals": total_new,
        "fav_sync": fav_res,
        "cooldown": get_cooldown_state(),
        "results": results,
    }


def collect_target_resources(target_detail: dict) -> list[dict]:
    seen = set()
    items: list[dict] = []
    for s in (target_detail.get("signals") or []):
        raw_content = str(s.get("content") or "").replace("\n", " ").strip()
        excerpt = (raw_content[:72] + "…") if len(raw_content) > 73 else raw_content
        for it in clues.flatten_resource_items(s.get("clues") or {}):
            key = (it["kind"], it["value"])
            if key not in seen:
                seen.add(key)
                items.append({
                    **it,
                    "source_author": s.get("author_name") or "",
                    "is_up": bool(s.get("is_up")),
                    "source_ts": int(s.get("source_ts") or 0),
                    "source_signal_id": int(s.get("id") or 0),
                    "source_channel": str(s.get("channel") or ""),
                    "source_jump_url": str(s.get("jump_url") or ""),
                    "source_excerpt": excerpt,
                })
    return items


def build_copy_summary(target_detail: dict, settings: dict | None = None) -> str:
    """Render user-customizable Markdown/AI summary with zero private coupling."""
    st = settings or db.get_settings()
    tpl = str(st.get("prompt_template") or db.DEFAULT_SETTINGS["prompt_template"])
    title = target_detail.get("title", "")
    author = target_detail.get("author", "")
    url = target_detail.get("jump_url") or (
        f"https://www.bilibili.com/video/{target_detail.get('bvid')}" if target_detail.get("bvid") else ""
    )
    note = str(target_detail.get("watch_note") or "").strip()
    note_line = f"- 备注：{note}\n" if note else ""

    resources = collect_target_resources(target_detail)
    res_lines = [f"  - [{r['label']}] {r['value']}" for r in resources[:10]]
    resources_block = ("- 已找到的链接与提取码：\n" + "\n".join(res_lines) + "\n") if res_lines else ""

    up_quotes = [s for s in (target_detail.get("signals") or []) if s.get("is_up") and s.get("content")][:8]
    q_lines = []
    for q in up_quotes:
        tag = "【新】" if not q.get("is_baseline") else "【原有】"
        txt = str(q.get("content") or "").replace("\n", " ").strip()[:240]
        q_lines.append(f"  - {tag} {txt}")
    quotes_block = ("- UP 主相关回复：\n" + "\n".join(q_lines) + "\n") if q_lines else ""

    try:
        return tpl.format(
            title=title,
            author=author,
            url=url,
            note_line=note_line,
            resources_block=resources_block,
            quotes_block=quotes_block,
        ).strip()
    except Exception:
        return f"《{title}》（UP：{author}）\n{url}\n{resources_block}{quotes_block}".strip()
