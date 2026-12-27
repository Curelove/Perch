"""Bilibili Private Message (PM) read-only watch & smart filter engine (Tier 1 logged-in).

Design guarantees:
- 100% strictly read-only on Bilibili (never sends messages, never marks messages as read).
- Supports both:
  1. Ordinary users waiting for a specific person / UP master to reply ('person' mode + optional 'only_after_my_msg').
  2. High-follower creators filtering noisy inboxes by relation scope, follower range, level range,
     official verification, keywords, exclude words, resource links, and daily/date time ranges ('rule' mode).
- Smart baseline on first scan of a rule: captures recent matching messages cleanly without flooding notifications.
- Lazy cached sender enrichment (6h TTL) to keep Bilibili API QPS minimal.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import time
import uuid

from perch import auth, bili_api, clues, db, network

PM_PRESETS = {
    "business": {
        "id": "business",
        "name": "商单与商务合作",
        "desc": "筛出商单、推广、品牌合作、报价咨询等商业私信",
        "relation_scope": "all",
        "keywords": "商单, 合作, 推广, 报价, 恰饭, 商务, 宣发, 投放, 品牌, 预算, 代理, 广告合作",
        "exclude_keywords": "兼职, 刷单, 贷款, 博彩",
        "min_followers": 0,
        "max_followers": 0,
        "min_level": 0,
        "max_level": 6,
        "official_only": False,
        "require_links": False,
        "only_after_my_msg": False,
    },
    "commission": {
        "id": "commission",
        "name": "约稿与委托接单",
        "desc": "筛出约稿、定制、排期、定金、工期等接单私信",
        "relation_scope": "all",
        "keywords": "约稿, 委托, 接单, 定金, 排期, 工期, 定制, 外包, 报价, 需求, 预算",
        "exclude_keywords": "",
        "min_followers": 0,
        "max_followers": 0,
        "min_level": 0,
        "max_level": 6,
        "official_only": False,
        "require_links": False,
        "only_after_my_msg": False,
    },
    "resource": {
        "id": "resource",
        "name": "发来链接或文件线索",
        "desc": "自动捞出私信里发来的网盘、开源仓库、提取码或联系方式",
        "relation_scope": "all",
        "keywords": "网盘, 链接, 提取码, 源码, 工程, 打包, 百度, 夸克, github",
        "exclude_keywords": "",
        "min_followers": 0,
        "max_followers": 0,
        "min_level": 0,
        "max_level": 6,
        "official_only": False,
        "require_links": True,
        "only_after_my_msg": False,
    },
    "high_value": {
        "id": "high_value",
        "name": "高粉或认证 UP 私信",
        "desc": "优先筛出粉丝数达到门槛或带官方认证标识的私信（可自由改区间）",
        "relation_scope": "all",
        "keywords": "",
        "exclude_keywords": "",
        "min_followers": 1000,
        "max_followers": 0,
        "min_level": 0,
        "max_level": 6,
        "official_only": False,
        "require_links": False,
        "only_after_my_msg": False,
    },
    "my_replies": {
        "id": "my_replies",
        "name": "我问过的人回复了",
        "desc": "只要是你先发过私信的人发来新回复，立刻提醒（适合日常问事等回信）",
        "relation_scope": "all",
        "keywords": "",
        "exclude_keywords": "",
        "min_followers": 0,
        "max_followers": 0,
        "min_level": 0,
        "max_level": 6,
        "official_only": False,
        "require_links": False,
        "only_after_my_msg": True,
    },
}

RELATION_LABELS = {
    "mutual": "互关好友",
    "following": "我关注的",
    "follower": "我的粉丝",
    "stranger": "未关注人",
}


def list_pm_presets() -> list[dict]:
    return [dict(v) for v in PM_PRESETS.values()]


def _split_words(raw: str) -> list[str]:
    if not raw:
        return []
    parts = [p.strip() for p in str(raw).replace("，", ",").replace("\n", ",").split(",")]
    return [p for p in parts if p]


def _fmt_fans(n: int) -> str:
    if n < 0:
        return ""
    if n >= 10000:
        return f"{n / 10000:.1f}万粉".replace(".0万粉", "万粉")
    return f"{n}粉"


def _normalize_session_ts(raw_ts: int) -> int:
    ts = int(raw_ts or 0)
    if ts > 10_000_000_000_000:  # microseconds
        return ts // 1_000_000
    if ts > 10_000_000_000:  # milliseconds
        return ts // 1000
    return ts


def classify_relation(relation_attr: int, be_relation_attr: int, *, session_is_follow: int = -1) -> str:
    """Classify bilateral relation into mutual | following | follower | stranger."""
    if relation_attr == 6 or be_relation_attr == 6:
        return "mutual"
    i_follow = (relation_attr == 2) or (relation_attr < 0 and session_is_follow == 1)
    they_follow = be_relation_attr == 2
    if i_follow and they_follow:
        return "mutual"
    if i_follow:
        return "following"
    if they_follow:
        return "follower"
    return "stranger"


def _parse_hhmm(val: str) -> int | None:
    s = str(val or "").strip()
    if not s or ":" not in s:
        return None
    try:
        hh, mm = s.split(":", 1)
        h, m = int(hh), int(mm)
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except Exception:
        return None
    return None


def _in_daily_window(ts: int, start_str: str, end_str: str) -> bool:
    s_min = _parse_hhmm(start_str)
    e_min = _parse_hhmm(end_str)
    if s_min is None or e_min is None:
        return True
    dt = datetime.fromtimestamp(ts)
    cur = dt.hour * 60 + dt.minute
    if s_min <= e_min:
        return s_min <= cur <= e_min
    # Overnight window e.g. 22:00 -> 08:00
    return cur >= s_min or cur <= e_min


def rule_needs_detailed_profile(rule: dict) -> bool:
    if int(rule.get("min_followers") or 0) > 0 or int(rule.get("max_followers") or 0) > 0:
        return True
    if int(rule.get("min_level") or 0) > 0 or int(rule.get("max_level") if rule.get("max_level") is not None else 6) < 6:
        return True
    if rule.get("official_only"):
        return True
    return False


def rule_needs_relation_api(rule: dict) -> bool:
    return str(rule.get("relation_scope") or "all") in ("mutual", "follower", "stranger")


def evaluate_pm_rule(
    rule: dict,
    msg: dict,
    sender_info: dict,
    session_info: dict,
    my_uid: int,
) -> tuple[bool, list[str], dict]:
    """Pure deterministic matcher for one incoming PM message against one rule.

    Returns: (matched, matched_reasons, extracted_clues).
    """
    sender_uid = int(msg.get("sender_uid") or 0)
    talker_id = int(msg.get("talker_id") or sender_uid)
    if not sender_uid or (my_uid and sender_uid == int(my_uid)):
        return False, [], {}
    if int(msg.get("msg_type") or 1) == 5:
        return False, [], {}

    reasons: list[str] = []
    target_uids = [int(u) for u in (rule.get("target_uids") or []) if int(u) > 0]
    scope = str(rule.get("relation_scope") or "all")
    if rule.get("mode") == "person" or scope == "specific":
        if not target_uids or (talker_id not in target_uids and sender_uid not in target_uids):
            return False, [], {}
        reasons.append("指定对象")
    else:
        if target_uids and talker_id not in target_uids and sender_uid not in target_uids:
            return False, [], {}
        rel_code = classify_relation(
            int(sender_info.get("relation_attr", -1)),
            int(sender_info.get("be_relation_attr", -1)),
            session_is_follow=int(session_info.get("is_follow", -1)),
        )
        if scope == "mutual" and rel_code != "mutual":
            return False, [], {}
        if scope == "following" and rel_code not in ("following", "mutual"):
            return False, [], {}
        if scope == "follower" and rel_code not in ("follower", "mutual"):
            return False, [], {}
        if scope == "stranger" and rel_code not in ("stranger", "follower"):
            # In Bilibili inbox, '未关注人' means I do NOT follow them (is_follow == 0)
            if int(session_info.get("is_follow", -1)) == 1 or rel_code in ("following", "mutual"):
                return False, [], {}
        if scope != "all":
            reasons.append(RELATION_LABELS.get(rel_code, "符合关系范围"))

    # Time & Date range
    msg_ts = int(msg.get("timestamp") or 0)
    date_from = int(rule.get("date_from") or 0)
    date_to = int(rule.get("date_to") or 0)
    if date_from > 0 and msg_ts < date_from:
        return False, [], {}
    if date_to > 0 and msg_ts > date_to:
        return False, [], {}
    if not _in_daily_window(msg_ts or db.now_ts(), str(rule.get("time_window_start") or ""), str(rule.get("time_window_end") or "")):
        return False, [], {}

    # Reply-after-my-message check
    if rule.get("only_after_my_msg"):
        last_my_ts = int(session_info.get("last_my_msg_ts") or 0)
        if last_my_ts <= 0 or msg_ts < last_my_ts:
            return False, [], {}
        reasons.append("回复了你的私信")

    # Sender numeric range filters (followers / level / official)
    min_fans = int(rule.get("min_followers") or 0)
    max_fans = int(rule.get("max_followers") or 0)
    fans = int(sender_info.get("followers", -1))
    if min_fans > 0:
        if fans < 0 or fans < min_fans:
            return False, [], {}
        reasons.append(_fmt_fans(fans))
    if max_fans > 0:
        if fans < 0 or fans > max_fans:
            return False, [], {}
        if _fmt_fans(fans) not in reasons:
            reasons.append(_fmt_fans(fans))

    min_lv = int(rule.get("min_level") or 0)
    max_lv = int(rule.get("max_level") if rule.get("max_level") is not None else 6)
    lv = int(sender_info.get("level") or 0)
    if min_lv > 0:
        if lv < min_lv:
            return False, [], {}
        reasons.append(f"Lv{lv}")
    if max_lv < 6:
        if lv <= 0 or lv > max_lv:
            return False, [], {}
        if f"Lv{lv}" not in reasons:
            reasons.append(f"Lv{lv}")

    off_type = int(sender_info.get("official_type", -1))
    if rule.get("official_only"):
        if off_type not in (0, 1):
            return False, [], {}
        reasons.append("机构认证" if off_type == 1 else "个人认证")

    # Content & Clues filtering
    content = str(msg.get("text") or "").strip()
    low_content = content.lower()
    for bad in _split_words(str(rule.get("exclude_keywords") or "")):
        if bad.lower() in low_content:
            return False, [], {}

    kw_list = _split_words(str(rule.get("keywords") or ""))
    extracted = clues.extract_clues(content, keywords=kw_list)
    has_resource = bool(extracted.get("has_direct_resource"))
    hit_kws = [kw for kw in kw_list if kw.lower() in low_content]

    if rule.get("require_links"):
        if not has_resource and not hit_kws:
            return False, [], {}
        if has_resource:
            reasons.append("含链接/提取码")
        if hit_kws:
            reasons.append(f"关键词：{hit_kws[0]}")
    elif kw_list:
        if not hit_kws:
            return False, [], {}
        reasons.append(f"关键词：{' / '.join(hit_kws[:2])}")
    elif has_resource:
        reasons.append("含链接/提取码")

    if not reasons:
        reasons.append("新私信")
    return True, reasons, extracted


def _get_logged_in_uid() -> int:
    cred = auth.load_session()
    if not cred or not cred.get("sessdata"):
        return 0
    try:
        return int(cred.get("dedeuserid") or 0)
    except Exception:
        return 0


def _enrich_sender(
    conn,
    uid: int,
    *,
    fallback_name: str = "",
    fallback_face: str = "",
    need_detail: bool = False,
    need_relation: bool = False,
) -> dict:
    cached = db.get_cached_pm_user(conn, uid)
    info = dict(cached) if cached else {
        "uid": uid,
        "name": fallback_name,
        "face": fallback_face,
        "followers": -1,
        "level": 0,
        "official_type": -1,
        "official_title": "",
        "relation_attr": -1,
        "be_relation_attr": -1,
    }
    if not info.get("name") and fallback_name:
        info["name"] = fallback_name
    if not info.get("face") and fallback_face:
        info["face"] = fallback_face

    dirty = False
    if need_detail and (int(info.get("followers", -1)) < 0 or int(info.get("level") or 0) <= 0):
        try:
            card = bili_api.fetch_user_card_detail(uid)
            info["name"] = card.get("name") or info.get("name") or ""
            info["face"] = card.get("face") or info.get("face") or ""
            info["followers"] = int(card.get("followers", -1))
            info["level"] = int(card.get("level") or 0)
            info["official_type"] = int(card.get("official_type", -1))
            info["official_title"] = str(card.get("official_title") or "")
            if card.get("following") and int(info.get("relation_attr", -1)) < 0:
                info["relation_attr"] = 2
            dirty = True
            time.sleep(0.12)
        except Exception:
            pass

    if need_relation and int(info.get("be_relation_attr", -1)) < 0:
        try:
            rel = bili_api.fetch_user_relation(uid)
            info["relation_attr"] = int(rel.get("relation_attr", 0))
            info["be_relation_attr"] = int(rel.get("be_relation_attr", 0))
            dirty = True
            time.sleep(0.12)
        except Exception:
            pass

    if dirty or (not cached and info.get("name")):
        db.upsert_cached_pm_user(conn, info)
    return info


def _fetch_merged_sessions(*, include_unfollow: bool = True, size: int = 30) -> list[dict]:
    """Fetch recent PM sessions cleanly, merging unfollow/folded inbox when requested."""
    merged: dict[tuple[int, int], dict] = {}
    types_to_fetch = [4, 2] if include_unfollow else [4]
    for st in types_to_fetch:
        try:
            data = bili_api.fetch_pm_sessions(
                session_type=st,
                size=size,
                unfollow_fold=0,
                group_fold=0,
            )
            for s in (data.get("session_list") or []):
                tid = int(s.get("talker_id") or 0)
                stype = int(s.get("session_type") or 1)
                if not tid or stype != 1:
                    continue
                if int(s.get("system_msg_type") or 0) > 0:
                    continue
                key = (tid, stype)
                if key not in merged:
                    merged[key] = s
        except network.RateLimitError:
            raise
        except Exception:
            if st == 4:
                raise
    out = list(merged.values())
    out.sort(key=lambda x: int(x.get("session_ts") or 0), reverse=True)
    return out


def fetch_recent_pm_contacts(limit: int = 30, db_path: Path | None = None) -> list[dict]:
    """Return recent Bilibili PM chat partners so users can pick someone in 1 click."""
    db.init_db(db_path)
    my_uid = _get_logged_in_uid()
    if not my_uid:
        raise RuntimeError("请先扫码登录 B 站后再读取最近私信联系人")

    sessions = _fetch_merged_sessions(include_unfollow=True, size=max(10, min(50, limit)))
    uids = [int(s.get("talker_id") or 0) for s in sessions if int(s.get("talker_id") or 0) > 0]
    batch_cards = bili_api.fetch_user_cards_batch(uids[:50])

    conn = db.get_conn(db_path)
    contacts: list[dict] = []
    try:
        for s in sessions[:limit]:
            tid = int(s.get("talker_id") or 0)
            acct = s.get("account_info") or {}
            card = batch_cards.get(tid) or {}
            name = str(card.get("name") or acct.get("name") or f"UID {tid}")
            face = network.normalize_bili_pic(str(card.get("face") or acct.get("pic_url") or ""))
            if card:
                db.upsert_cached_pm_user(conn, card)
            last_msg = s.get("last_msg") or {}
            preview, _ = bili_api.parse_pm_msg_content(
                int(last_msg.get("msg_type") or 1),
                str(last_msg.get("content") or ""),
            )
            contacts.append({
                "uid": tid,
                "name": name,
                "face": face,
                "level": int(card.get("level") or 0),
                "official_type": int(card.get("official_type", -1)),
                "official_title": str(card.get("official_title") or ""),
                "is_follow": bool(s.get("is_follow")),
                "unread_count": int(s.get("unread_count") or 0),
                "last_msg_text": preview[:80],
                "last_msg_from_me": int(last_msg.get("sender_uid") or 0) == my_uid,
                "last_ts": _normalize_session_ts(int(last_msg.get("timestamp") or s.get("session_ts") or 0)),
            })
        conn.commit()
    finally:
        conn.close()
    return contacts


def resolve_user_for_person_watch(raw_input: str) -> dict:
    """Resolve UID / space URL / nickname into a concrete {uid, name, face}."""
    text = str(raw_input or "").strip()
    if not text:
        raise ValueError("请输入对方 B 站昵称、UID 或主页链接")
    uid = bili_api.extract_uid_from_text(text)
    if uid:
        try:
            card = bili_api.fetch_user_card_detail(uid)
            return {
                "uid": uid,
                "name": card.get("name") or f"UID {uid}",
                "face": card.get("face") or "",
                "followers": int(card.get("followers", -1)),
            }
        except Exception:
            return {"uid": uid, "name": f"UID {uid}", "face": "", "followers": -1}

    users = bili_api.search_users_by_nickname(text, limit=5)
    if not users:
        raise ValueError(f"没有找到昵称包含「{text}」的 B 站用户，试试直接贴对方主页链接或 UID")
    exact = next((u for u in users if u["uname"].lower() == text.lower()), users[0])
    return {
        "uid": int(exact["uid"]),
        "name": str(exact["uname"]),
        "face": str(exact["face"]),
        "followers": int(exact.get("fans") or 0),
    }


def create_or_update_rule(payload: dict, db_path: Path | None = None, *, scan_now: bool = True) -> dict:
    """Create or update a PM watch rule ('person' or 'rule') and run optional initial baseline scan."""
    db.init_db(db_path)
    mode = "person" if payload.get("mode") == "person" else "rule"
    rid = str(payload.get("id") or "").strip()

    target_uids: list[int] = []
    target_meta: dict[str, dict] = dict(payload.get("target_meta") or {})
    for u in (payload.get("target_uids") or []):
        try:
            ui = int(u)
            if ui > 0 and ui not in target_uids:
                target_uids.append(ui)
        except Exception:
            pass

    # Allow passing raw user query (UID / space link / nickname) directly
    raw_user = str(payload.get("user_input") or "").strip()
    if raw_user and not target_uids:
        resolved = resolve_user_for_person_watch(raw_user)
        target_uids.append(resolved["uid"])
        target_meta[str(resolved["uid"])] = {
            "name": resolved["name"],
            "face": resolved["face"],
        }

    # Resolve names for any bare UIDs missing metadata
    missing_uids = [u for u in target_uids if str(u) not in target_meta]
    if missing_uids:
        cards = bili_api.fetch_user_cards_batch(missing_uids)
        for u in missing_uids:
            c = cards.get(u) or {}
            target_meta[str(u)] = {
                "name": str(c.get("name") or f"UID {u}"),
                "face": str(c.get("face") or ""),
            }

    if mode == "person" and not target_uids:
        raise ValueError("请指定至少一位要蹲回复的用户（可从最近私信选择，或粘贴对方主页链接/UID）")

    if not rid:
        if mode == "person" and len(target_uids) == 1:
            rid = f"pm_person_{target_uids[0]}"
        else:
            rid = f"pm_rule_{uuid.uuid4().hex[:8]}"

    name = str(payload.get("name") or "").strip()
    if not name:
        if mode == "person":
            first_name = (target_meta.get(str(target_uids[0])) or {}).get("name") or f"UID {target_uids[0]}"
            name = f"等 {first_name} 回复" if len(target_uids) == 1 else f"等 {first_name} 等 {len(target_uids)} 人回复"
        else:
            preset_id = str(payload.get("preset_id") or "")
            preset = PM_PRESETS.get(preset_id)
            name = preset["name"] if preset else "自定义私信筛选"

    rel_scope = str(payload.get("relation_scope") or ("specific" if mode == "person" else "all"))
    if rel_scope not in ("all", "mutual", "following", "follower", "stranger", "specific"):
        rel_scope = "all"

    rule_rec = {
        "id": rid,
        "mode": mode,
        "name": name,
        "enabled": bool(payload.get("enabled", True)),
        "muted": bool(payload.get("muted", False)),
        "target_uids": target_uids,
        "target_meta": target_meta,
        "relation_scope": rel_scope,
        "min_followers": int(payload.get("min_followers") or 0),
        "max_followers": int(payload.get("max_followers") or 0),
        "min_level": int(payload.get("min_level") or 0),
        "max_level": int(payload.get("max_level") if payload.get("max_level") is not None else 6),
        "official_only": bool(payload.get("official_only", False)),
        "keywords": str(payload.get("keywords") or "").strip(),
        "exclude_keywords": str(payload.get("exclude_keywords") or "").strip(),
        "require_links": bool(payload.get("require_links", False)),
        "only_after_my_msg": bool(payload.get("only_after_my_msg", False)),
        "time_window_start": str(payload.get("time_window_start") or "").strip(),
        "time_window_end": str(payload.get("time_window_end") or "").strip(),
        "date_from": int(payload.get("date_from") or 0),
        "date_to": int(payload.get("date_to") or 0),
        "preset_id": str(payload.get("preset_id") or "").strip(),
        "note": str(payload.get("note") or "").strip(),
    }
    saved = db.upsert_pm_rule(rule_rec, db_path)
    scan_res = None
    if scan_now and _get_logged_in_uid():
        try:
            scan_res = poll_pm_rules(trigger="rule_save", only_rule_id=rid, db_path=db_path)
            saved = db.get_pm_rule_detail(rid, db_path) or saved
        except Exception as exc:
            scan_res = {"ok": False, "error": str(exc)}
    return {"ok": True, "rule": saved, "scan": scan_res}


def poll_pm_rules(
    *,
    trigger: str = "scheduler",
    only_rule_id: str = "",
    db_path: Path | None = None,
) -> dict:
    """Incrementally poll Bilibili PM sessions and match against enabled rules (strictly read-only)."""
    db.init_db(db_path)
    my_uid = _get_logged_in_uid()
    if not my_uid:
        return {"ok": True, "skipped": "not_logged_in", "checked_sessions": 0, "new_matches": 0}

    all_rules = db.list_pm_rules_with_counts(db_path)
    rules = [
        r for r in all_rules
        if r.get("enabled") and (not only_rule_id or r["id"] == only_rule_id)
    ]
    if not rules:
        return {"ok": True, "skipped": "no_enabled_rules", "checked_sessions": 0, "new_matches": 0}

    include_unfollow = any(
        r.get("relation_scope") in ("all", "stranger", "follower") or r.get("mode") == "person"
        for r in rules
    )
    sessions = _fetch_merged_sessions(include_unfollow=include_unfollow, size=40)

    # Also ensure explicit person-mode UIDs not in top-40 recent sessions still get checked directly
    sessions_by_tid: dict[int, dict] = {int(s["talker_id"]): s for s in sessions}
    explicit_uids: set[int] = set()
    for r in rules:
        for u in (r.get("target_uids") or []):
            explicit_uids.add(int(u))
    for u in explicit_uids:
        if u not in sessions_by_tid:
            sessions_by_tid[u] = {
                "talker_id": u,
                "session_type": 1,
                "is_follow": -1,
                "max_seqno": 0,
                "last_msg": {},
                "account_info": {},
                "_synthetic": True,
            }

    # Batch-fetch basic user cards for all active session talkers in 1 call
    all_tids = list(sessions_by_tid.keys())
    batch_cards = bili_api.fetch_user_cards_batch(all_tids[:50])

    conn = db.get_conn(db_path)
    now = db.now_ts()
    checked_sessions = 0
    new_matches = 0
    baseline_matches = 0
    try:
        for tid, card in batch_cards.items():
            db.upsert_cached_pm_user(conn, card)

        # Load existing session cursors
        crows = conn.execute("SELECT * FROM pm_session_cursors").fetchall()
        cursors = {(int(r["talker_id"]), int(r["session_type"])): dict(r) for r in crows}

        any_rule_needs_baseline = any(not r.get("baseline_done") for r in rules)

        for tid, s in sessions_by_tid.items():
            stype = int(s.get("session_type") or 1)
            cur = cursors.get((tid, stype)) or {"last_seqno": 0, "last_my_msg_ts": 0}
            max_seq = int(s.get("max_seqno") or 0)
            last_seq = int(cur.get("last_seqno") or 0)

            # Determine which rules could possibly apply to this session
            candidate_rules = []
            for r in rules:
                tuids = r.get("target_uids") or []
                if r.get("mode") == "person" or r.get("relation_scope") == "specific":
                    if tid not in tuids:
                        continue
                elif tuids and tid not in tuids:
                    continue
                candidate_rules.append(r)

            if not candidate_rules:
                continue

            needs_fetch = (
                bool(s.get("_synthetic"))
                or max_seq > last_seq
                or any(not r.get("baseline_done") for r in candidate_rules)
            )
            if not needs_fetch:
                continue

            # Fetch messages for this session (read-only!)
            begin_seq = 0 if any(not r.get("baseline_done") for r in candidate_rules) else last_seq
            try:
                mdata = bili_api.fetch_pm_session_msgs(
                    tid,
                    session_type=stype,
                    size=20,
                    begin_seqno=begin_seq,
                )
            except network.RateLimitError:
                raise
            except Exception:
                continue

            checked_sessions += 1
            raw_msgs = list(mdata.get("messages") or [])
            raw_msgs.sort(key=lambda m: int(m.get("msg_seqno") or m.get("timestamp") or 0))

            last_my_ts = int(cur.get("last_my_msg_ts") or 0)
            highest_seq = max(last_seq, max_seq)
            parsed_msgs: list[dict] = []
            for rm in raw_msgs:
                seq = int(rm.get("msg_seqno") or 0)
                if seq > highest_seq:
                    highest_seq = seq
                suid = int(rm.get("sender_uid") or 0)
                mts = _normalize_session_ts(int(rm.get("timestamp") or 0))
                if suid == my_uid and mts > last_my_ts:
                    last_my_ts = mts
                text, imgs = bili_api.parse_pm_msg_content(
                    int(rm.get("msg_type") or 1),
                    str(rm.get("content") or ""),
                )
                parsed_msgs.append({
                    "talker_id": tid,
                    "sender_uid": suid,
                    "msg_key": str(rm.get("msg_key") or seq),
                    "msg_seqno": seq,
                    "msg_type": int(rm.get("msg_type") or 1),
                    "text": text,
                    "images": imgs,
                    "timestamp": mts,
                })

            # Update cursor immediately
            conn.execute(
                """
                INSERT INTO pm_session_cursors(talker_id, session_type, last_seqno, last_my_msg_ts, last_checked_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(talker_id, session_type) DO UPDATE SET
                    last_seqno = MAX(pm_session_cursors.last_seqno, excluded.last_seqno),
                    last_my_msg_ts = MAX(pm_session_cursors.last_my_msg_ts, excluded.last_my_msg_ts),
                    last_checked_at = excluded.last_checked_at
                """,
                (tid, stype, highest_seq, last_my_ts, now),
            )

            incoming_msgs = [m for m in parsed_msgs if m["sender_uid"] and m["sender_uid"] != my_uid]
            if not incoming_msgs:
                continue

            acct = s.get("account_info") or {}
            fb_card = batch_cards.get(tid) or {}
            fb_name = str(fb_card.get("name") or acct.get("name") or f"UID {tid}")
            fb_face = network.normalize_bili_pic(str(fb_card.get("face") or acct.get("pic_url") or ""))

            need_detail = any(rule_needs_detailed_profile(r) for r in candidate_rules)
            need_rel = any(rule_needs_relation_api(r) for r in candidate_rules)
            sender_info = _enrich_sender(
                conn,
                tid,
                fallback_name=fb_name,
                fallback_face=fb_face,
                need_detail=need_detail,
                need_relation=need_rel,
            )
            rel_code = classify_relation(
                int(sender_info.get("relation_attr", -1)),
                int(sender_info.get("be_relation_attr", -1)),
                session_is_follow=int(s.get("is_follow", -1)),
            )
            rel_label = RELATION_LABELS.get(rel_code, "")
            session_ctx = {
                "is_follow": int(s.get("is_follow", -1)),
                "last_my_msg_ts": last_my_ts,
            }

            for r in candidate_rules:
                is_base = not bool(r.get("baseline_done"))
                rule_matched_ts = 0
                for m in incoming_msgs:
                    # For non-baseline runs, skip messages already below previous cursor
                    if not is_base and last_seq > 0 and m["msg_seqno"] > 0 and m["msg_seqno"] <= last_seq:
                        continue
                    matched, reasons, extracted = evaluate_pm_rule(r, m, sender_info, session_ctx, my_uid)
                    if not matched:
                        continue
                    # Enrich avatar/followers lazily for matched messages if we haven't yet
                    if int(sender_info.get("followers", -1)) < 0 and not is_base:
                        sender_info = _enrich_sender(
                            conn,
                            tid,
                            fallback_name=fb_name,
                            fallback_face=fb_face,
                            need_detail=True,
                            need_relation=False,
                        )
                    off_label = ""
                    if int(sender_info.get("official_type", -1)) in (0, 1):
                        off_label = str(sender_info.get("official_title") or ("机构认证" if sender_info["official_type"] == 1 else "个人认证"))
                    notify_status = "baseline" if is_base else ("muted" if r.get("muted") else "pending")
                    row_id = db.insert_pm_message_if_new(
                        conn,
                        {
                            "rule_id": r["id"],
                            "fingerprint": f"pm:{r['id']}:{tid}:{m['msg_key']}",
                            "talker_id": tid,
                            "sender_uid": m["sender_uid"],
                            "sender_name": str(sender_info.get("name") or fb_name),
                            "sender_face": str(sender_info.get("face") or fb_face),
                            "sender_followers": int(sender_info.get("followers", -1)),
                            "sender_level": int(sender_info.get("level") or 0),
                            "sender_official": off_label,
                            "relation_label": rel_label,
                            "session_type": stype,
                            "msg_key": m["msg_key"],
                            "msg_seqno": m["msg_seqno"],
                            "msg_type": m["msg_type"],
                            "content": m["text"],
                            "images": m["images"],
                            "clues": extracted,
                            "matched_reasons": reasons,
                            "is_baseline": is_base,
                            "notify_status": notify_status,
                            "jump_url": f"https://message.bilibili.com/#/whisper/mid{tid}",
                            "source_ts": m["timestamp"] or now,
                        },
                    )
                    if row_id > 0:
                        if is_base:
                            baseline_matches += 1
                        else:
                            new_matches += 1
                        if (m["timestamp"] or now) > rule_matched_ts:
                            rule_matched_ts = m["timestamp"] or now

                if rule_matched_ts > 0:
                    conn.execute(
                        "UPDATE pm_rules SET last_match_at = MAX(last_match_at, ?) WHERE id = ?",
                        (rule_matched_ts, r["id"]),
                    )

            time.sleep(0.08)

        # Mark all polled rules as baseline_done and update last_checked_at
        for r in rules:
            conn.execute(
                "UPDATE pm_rules SET baseline_done = 1, last_checked_at = ?, last_error = '' WHERE id = ?",
                (now, r["id"]),
            )
        conn.commit()
    except Exception as exc:
        try:
            for r in rules:
                conn.execute("UPDATE pm_rules SET last_error = ? WHERE id = ?", (str(exc)[:300], r["id"]))
            conn.commit()
        except Exception:
            pass
        raise
    finally:
        conn.close()

    return {
        "ok": True,
        "trigger": trigger,
        "checked_sessions": checked_sessions,
        "new_matches": new_matches,
        "baseline_matches": baseline_matches,
        "had_baseline": any_rule_needs_baseline,
    }
