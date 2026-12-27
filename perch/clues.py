"""Clue & obfuscated-link extractor + everyday scenario presets."""

from __future__ import annotations

import re

PRESETS: dict[str, dict] = {
    "resources": {
        "id": "resources",
        "name": "工具与开源资源",
        "desc": "GitHub、网盘、提取码、教程与开源链接",
        "keywords": [
            "github", "开源", "仓库", "代码", "夸克", "百度网盘", "网盘", "蓝奏",
            "123网盘", "阿里网盘", "提取码", "提示词", "prompt", "教程", "整理",
            "链接", "置顶", "已发", "发评论区", "发动态", "专栏", "skill", "工作流",
        ],
    },
    "gaming": {
        "id": "gaming",
        "name": "游戏 Mod 与攻略",
        "desc": "补丁、汉化、模组、整合包与创意工坊",
        "keywords": [
            "mod", "模组", "补丁", "汉化", "整合包", "创意工坊", "n网", "nexus",
            "下载", "网盘", "夸克", "提取码", "更新", "修复", "链接", "置顶", "配置",
        ],
    },
    "creative": {
        "id": "creative",
        "name": "素材与模型配布",
        "desc": "模型配布、工程文件、笔刷、预设与解压密码",
        "keywords": [
            "配布", "模型", "工程", "笔刷", "预设", "动作数据", "镜头", "渲染",
            "密码", "提示", "网盘", "夸克", "百度网盘", "蓝奏", "置顶", "链接", "专栏",
        ],
    },
    "series": {
        "id": "series",
        "name": "连载与后续更新",
        "desc": "下集、续集、分P、合集与澄清后续",
        "keywords": [
            "后续", "下集", "续集", "第二期", "更新", "更了", "已更", "合集",
            "分p", "辟谣", "澄清", "进度", "置顶", "动态", "专栏", "新视频",
        ],
    },
}

DEFAULT_PRESET_ID = "resources"
DEFAULT_KEYWORDS = list(PRESETS[DEFAULT_PRESET_ID]["keywords"])

GITHUB_URL_RE = re.compile(
    r"https?://(?:www\.)?github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[^\s\]\)）】\"'<>]*)?",
    re.IGNORECASE,
)
GITEE_URL_RE = re.compile(
    r"https?://(?:www\.)?gitee\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[^\s\]\)）】\"'<>]*)?",
    re.IGNORECASE,
)
HF_URL_RE = re.compile(
    r"https?://(?:www\.)?huggingface\.co/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?(?:/[^\s\]\)）】\"'<>]*)?",
    re.IGNORECASE,
)
NETDISK_URL_RE = re.compile(
    r"https?://(?:pan\.quark\.cn|pan\.baidu\.com|www\.alipan\.com|www\.aliyundrive\.com|"
    r"www\.123pan\.com|www\.123684\.com|www\.123865\.com|www\.123912\.com|"
    r"[a-z0-9-]+\.lanzou[a-z]\.com|drive\.google\.com|mega\.nz)/[^\s\]\)）】\"'<>]+",
    re.IGNORECASE,
)
GENERIC_URL_RE = re.compile(
    r"https?://[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/[^\s\]\)）】\"'<>]*)?",
    re.IGNORECASE,
)

# Obfuscated anti-censor links commonly posted in Bilibili comments:
# e.g. "github点com/foo/bar", "github . com / foo / bar", "pan.quark.cn / s / abc123", "pan点baidu点com/s/1xxx"
OBFUSCATED_GITHUB_RE = re.compile(
    r"(?<!://)(?:www\s*(?:\.|点|。)\s*)?github\s*(?:\.|点|。)\s*com\s*/\s*"
    r"([A-Za-z0-9_.-]{2,39})\s*/\s*([A-Za-z0-9_.-]{2,64})",
    re.IGNORECASE,
)
OBFUSCATED_QUARK_RE = re.compile(
    r"(?<!://)pan\s*(?:\.|点|。)\s*quark\s*(?:\.|点|。)\s*cn\s*/\s*s\s*/\s*([A-Za-z0-9_-]{6,32})",
    re.IGNORECASE,
)
OBFUSCATED_BAIDU_RE = re.compile(
    r"(?<!://)pan\s*(?:\.|点|。)\s*baidu\s*(?:\.|点|。)\s*com\s*/\s*s\s*/\s*([A-Za-z0-9_-]{8,40})",
    re.IGNORECASE,
)
OBFUSCATED_ALIPAN_RE = re.compile(
    r"(?<!://)(?:www\s*(?:\.|点|。)\s*)?(?:alipan|aliyundrive)\s*(?:\.|点|。)\s*com\s*/\s*s\s*/\s*([A-Za-z0-9_-]{6,32})",
    re.IGNORECASE,
)
BARE_NETDISK_CODE_RE = re.compile(
    r"(?:夸克|百度网盘?|度盘|网盘)[^A-Za-z0-9/]{0,8}/s/([A-Za-z0-9_-]{8,32})",
    re.IGNORECASE,
)

BILI_BV_RE = re.compile(r"\b(BV[0-9A-Za-z]{10})\b")
BILI_CV_RE = re.compile(r"\b(cv\d{5,})\b", re.IGNORECASE)
EXTRACT_CODE_RE = re.compile(r"(?:提取码|密码|口令|暗号|解压码|解压密码)\s*[:：=是为]?\s*([A-Za-z0-9]{4,12})")
QQ_GROUP_OR_ID_RE = re.compile(r"(?:加我|QQ|qq|群|企鹅|扣扣|联系)[^0-9]{0,12}(\d{7,11})")
SHORTHAND_REPO_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])([A-Za-z0-9][A-Za-z0-9-]{1,38}/[A-Za-z0-9_.-]{2,64})(?![A-Za-z0-9_.-])"
)

SHORTHAND_FALSE_POSITIVES = {
    "http/1", "https/1", "utf/8", "mp4/mkv", "ae/pr", "pr/ae", "win/mac",
    "ios/android", "2d/3d", "3d/2d", "ai/ml", "ui/ux", "c/c", "b/s", "c/s",
    "pro/plus", "plus/pro", "gpt/claude", "python/blender", "blender/python",
    "up/主", "pc/pe", "cpu/gpu", "ram/rom",
}


def _clean_url(url: str) -> str:
    return url.rstrip(".,;:!?。，；：！？）】』」'\"")


def get_preset_keywords(preset_id: str) -> list[str]:
    preset = PRESETS.get(preset_id) or PRESETS[DEFAULT_PRESET_ID]
    return list(preset["keywords"])


def extract_clues(
    text: str,
    extra_urls: list[str] | None = None,
    keywords: list[str] | None = None,
    has_images: bool = False,
) -> dict:
    """Extract links, obfuscated links, netdisk codes, BV/CV refs, and keyword hits."""
    raw_text = str(text or "")
    combined_parts = [raw_text]
    if extra_urls:
        combined_parts.extend(str(u) for u in extra_urls if u)
    blob = "\n".join(combined_parts)

    github_urls: list[str] = []
    gitee_urls: list[str] = []
    hf_urls: list[str] = []
    netdisk_urls: list[str] = []
    other_urls: list[str] = []

    seen_u: set[str] = set()

    def _add(target: list[str], u: str) -> None:
        cu = _clean_url(u)
        if cu and cu not in seen_u:
            seen_u.add(cu)
            target.append(cu)

    for m in GITHUB_URL_RE.findall(blob):
        _add(github_urls, m)
    for m in GITEE_URL_RE.findall(blob):
        _add(gitee_urls, m)
    for m in HF_URL_RE.findall(blob):
        _add(hf_urls, m)
    for m in NETDISK_URL_RE.findall(blob):
        _add(netdisk_urls, m)

    # Recover obfuscated anti-censor links
    for owner, repo in OBFUSCATED_GITHUB_RE.findall(raw_text):
        _add(github_urls, f"https://github.com/{owner}/{repo}")
    for code in OBFUSCATED_QUARK_RE.findall(raw_text):
        _add(netdisk_urls, f"https://pan.quark.cn/s/{code}")
    for code in OBFUSCATED_BAIDU_RE.findall(raw_text):
        _add(netdisk_urls, f"https://pan.baidu.com/s/{code}")
    for code in OBFUSCATED_ALIPAN_RE.findall(raw_text):
        _add(netdisk_urls, f"https://www.alipan.com/s/{code}")
    for m_obj in BARE_NETDISK_CODE_RE.finditer(raw_text):
        prefix = m_obj.group(0)
        code = m_obj.group(1)
        if "夸克" in prefix:
            _add(netdisk_urls, f"https://pan.quark.cn/s/{code}")
        elif "百度" in prefix or "度盘" in prefix:
            _add(netdisk_urls, f"https://pan.baidu.com/s/{code}")

    for m in GENERIC_URL_RE.findall(blob):
        cu = _clean_url(m)
        if cu in seen_u:
            continue
        low_u = cu.lower()
        if any(
            skip in low_u
            for skip in (
                "hdslb.com/bfs/emote",
                "search.bilibili.com/all?keyword=",
                "www.bilibili.com/blackboard/",
            )
        ):
            continue
        _add(other_urls, cu)

    extract_codes = list(dict.fromkeys(EXTRACT_CODE_RE.findall(blob)))
    contacts = list(dict.fromkeys(QQ_GROUP_OR_ID_RE.findall(blob)))
    bvids = list(dict.fromkeys(BILI_BV_RE.findall(blob)))
    cvids = list(dict.fromkeys(c.lower() for c in BILI_CV_RE.findall(blob)))

    shorthand_repos: list[str] = []
    for cand in SHORTHAND_REPO_RE.findall(raw_text):
        low = cand.lower()
        if low in SHORTHAND_FALSE_POSITIVES:
            continue
        if any(cand in u for u in github_urls + gitee_urls + hf_urls + netdisk_urls + other_urls):
            continue
        left, right = cand.split("/", 1)
        if left.isdigit() or right.isdigit():
            continue
        if (
            re.search(r"[a-zA-Z]", left)
            and re.search(r"[a-zA-Z]", right)
            and len(left) >= 3
            and len(right) >= 3
        ):
            if cand not in shorthand_repos:
                shorthand_repos.append(cand)

    kw_list = keywords if keywords is not None else DEFAULT_KEYWORDS
    low_blob = blob.lower()
    matched_keywords: list[str] = []
    for kw in kw_list:
        k = str(kw or "").strip()
        if k and k.lower() in low_blob and k not in matched_keywords:
            matched_keywords.append(k)

    has_direct_resource = bool(
        github_urls or gitee_urls or hf_urls or netdisk_urls or other_urls or extract_codes
    )
    has_actionable_hint = bool(
        has_direct_resource or contacts or shorthand_repos or cvids or matched_keywords or has_images
    )

    return {
        "github_urls": github_urls,
        "gitee_urls": gitee_urls,
        "hf_urls": hf_urls,
        "netdisk_urls": netdisk_urls,
        "other_urls": other_urls,
        "shorthand_repos": shorthand_repos,
        "extract_codes": extract_codes,
        "contacts": contacts,
        "bvids": bvids,
        "cvids": cvids,
        "matched_keywords": matched_keywords,
        "has_direct_resource": has_direct_resource,
        "has_actionable_hint": has_actionable_hint,
    }


def flatten_resource_items(clues: dict) -> list[dict]:
    items: list[dict] = []
    for u in clues.get("github_urls") or []:
        items.append({"kind": "github", "label": "GitHub", "value": u, "url": u})
    for u in clues.get("netdisk_urls") or []:
        items.append({"kind": "netdisk", "label": "网盘", "value": u, "url": u})
    for u in clues.get("gitee_urls") or []:
        items.append({"kind": "gitee", "label": "Gitee", "value": u, "url": u})
    for u in clues.get("hf_urls") or []:
        items.append({"kind": "huggingface", "label": "HuggingFace", "value": u, "url": u})
    for u in clues.get("other_urls") or []:
        items.append({"kind": "link", "label": "外链", "value": u, "url": u})
    for c in clues.get("extract_codes") or []:
        items.append({"kind": "code", "label": "提取码", "value": c, "url": ""})
    for r in clues.get("shorthand_repos") or []:
        items.append({"kind": "repo", "label": "仓库名", "value": r, "url": f"https://github.com/{r}"})
    for q in clues.get("contacts") or []:
        items.append({"kind": "contact", "label": "联系方式", "value": q, "url": ""})
    for cv in clues.get("cvids") or []:
        items.append({"kind": "column", "label": "专栏", "value": cv, "url": f"https://www.bilibili.com/read/{cv}"})
    return items


def classify_signal_priority(channel: str, is_up: bool, clues: dict) -> str:
    if channel in ("pinned_added", "pinned_changed", "pinned_removed", "desc_changed", "pages_added", "season_added"):
        return "high"
    if channel in ("up_comment", "up_subreply"):
        return "high"
    if channel == "up_dynamic":
        return "high" if clues.get("has_actionable_hint") else "medium"
    if channel == "community_clue":
        return "medium" if clues.get("has_direct_resource") else "low"
    return "high" if is_up else "low"
