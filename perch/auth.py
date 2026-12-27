"""Dual-tier Bilibili auth engine:
- Tier 0 (Default, Zero Login): pure anon for comment lists/views/public favs;
  guest SPI fingerprint (buvid3/buvid4) + WBI signing for dynamics, sub-replies, and user search.
- Tier 1 (Optional Enhancement): official passport.bilibili.com QR login only,
  stored encrypted at rest with Windows DPAPI (CryptProtectData, current user scope).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import urllib.parse

from perch import network, paths, qr_svg

_WBI_MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
]

_TRUSTED_QR_HOSTS = {
    "passport.bilibili.com",
    "passport.biligame.com",
    "www.bilibili.com",
    "account.bilibili.com",
    "sso.bilibili.com",
}

_COOKIE_FIELDS = {
    "sessdata": "SESSDATA",
    "bili_jct": "bili_jct",
    "dedeuserid": "DedeUserID",
    "buvid3": "buvid3",
    "buvid4": "buvid4",
}

_GUEST_LOCK = threading.Lock()
_GUEST_FP: dict[str, object] = {"buvid3": "", "buvid4": "", "fetched_at": 0.0}

_WBI_LOCK = threading.Lock()
_WBI_CACHE: dict[str, object] = {"mixin_key": "", "fetched_at": 0.0}

_QR_LOCK = threading.Lock()
_ACTIVE_QR: dict[str, dict] = {}


# ===== Windows DPAPI encryption (zero third-party dependency) =====

if sys.platform == "win32":
    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]


def _dpapi_protect(plaintext: bytes) -> bytes:
    if sys.platform != "win32":
        return plaintext
    buf = ctypes.create_string_buffer(plaintext, len(plaintext))
    in_blob = _DATA_BLOB(len(plaintext), buf)
    out_blob = _DATA_BLOB()
    # CRYPTPROTECT_UI_FORBIDDEN = 0x01
    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "PerchBiliSession",
        None,
        None,
        None,
        0x01,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(ciphertext: bytes) -> bytes:
    if sys.platform != "win32":
        return ciphertext
    buf = ctypes.create_string_buffer(ciphertext, len(ciphertext))
    in_blob = _DATA_BLOB(len(ciphertext), buf)
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0x01,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _kernel32.LocalFree(out_blob.pbData)


# ===== Credential Storage =====

def build_cookie_header(cred: dict | None) -> str:
    if not cred:
        return ""
    parts: list[str] = []
    for k, header_name in _COOKIE_FIELDS.items():
        val = cred.get(k)
        if val is None or val == "":
            continue
        s = str(val).strip()
        if not s or not re.fullmatch(r"[!-:<-~]{1,8192}", s):
            continue
        parts.append(f"{header_name}={s}")
    return "; ".join(parts)


def save_session(cred: dict, store_path: Path | None = None) -> Path:
    target = store_path or paths.get_auth_store_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    clean = {
        "sessdata": str(cred.get("sessdata") or "").strip(),
        "bili_jct": str(cred.get("bili_jct") or "").strip(),
        "dedeuserid": str(cred.get("dedeuserid") or "").strip(),
        "buvid3": str(cred.get("buvid3") or "").strip(),
        "buvid4": str(cred.get("buvid4") or "").strip(),
        "ac_time_value": str(cred.get("ac_time_value") or "").strip(),
        "saved_at": int(time.time()),
    }
    if not clean["sessdata"]:
        raise ValueError("凭证缺少 SESSDATA")
    raw = json.dumps(clean, ensure_ascii=False).encode("utf-8")
    blob = _dpapi_protect(raw)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(blob)
    if sys.platform != "win32":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    tmp.replace(target)
    return target


def load_session(store_path: Path | None = None) -> dict | None:
    target = store_path or paths.get_auth_store_path()
    if not target.exists():
        return None
    try:
        raw = _dpapi_unprotect(target.read_bytes())
        data = json.loads(raw.decode("utf-8"))
        if isinstance(data, dict) and data.get("sessdata"):
            return data
    except Exception:
        return None
    return None


def clear_session(store_path: Path | None = None) -> bool:
    target = store_path or paths.get_auth_store_path()
    if target.exists():
        target.unlink(missing_ok=True)
        return True
    return False


# ===== Guest Fingerprint (Tier 0) & WBI Signer =====

def get_guest_fingerprint(force: bool = False) -> dict[str, str]:
    now = time.time()
    with _GUEST_LOCK:
        if (
            not force
            and _GUEST_FP["buvid3"]
            and now - float(_GUEST_FP["fetched_at"]) < 21600
        ):
            return {
                "buvid3": str(_GUEST_FP["buvid3"]),
                "buvid4": str(_GUEST_FP["buvid4"]),
            }
    try:
        resp = network.bili_get_json("https://api.bilibili.com/x/frontend/finger/spi", timeout=8.0)
        data = resp.get("data") or {}
        b3 = str(data.get("b_3") or "").strip()
        b4 = str(data.get("b_4") or "").strip()
        if b3:
            with _GUEST_LOCK:
                _GUEST_FP["buvid3"] = b3
                _GUEST_FP["buvid4"] = b4
                _GUEST_FP["fetched_at"] = now
            return {"buvid3": b3, "buvid4": b4}
    except Exception:
        pass
    return {"buvid3": str(_GUEST_FP["buvid3"] or ""), "buvid4": str(_GUEST_FP["buvid4"] or "")}


def get_guest_cookie_header() -> str:
    fp = get_guest_fingerprint()
    return build_cookie_header(fp)


def get_wbi_mixin_key(cookie: str = "", force: bool = False) -> str:
    now = time.time()
    with _WBI_LOCK:
        if (
            not force
            and _WBI_CACHE["mixin_key"]
            and now - float(_WBI_CACHE["fetched_at"]) < 1800
        ):
            return str(_WBI_CACHE["mixin_key"])
    nav = network.bili_get_json(
        "https://api.bilibili.com/x/web-interface/nav",
        cookie=cookie,
        timeout=10.0,
    )
    wbi_img = ((nav.get("data") or {}).get("wbi_img")) or {}
    img_url = str(wbi_img.get("img_url") or "")
    sub_url = str(wbi_img.get("sub_url") or "")
    img_key = img_url.rsplit("/", 1)[-1].split(".")[0] if img_url else ""
    sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0] if sub_url else ""
    raw = img_key + sub_key
    if len(raw) < 32:
        return ""
    mixin = "".join(raw[i] for i in _WBI_MIXIN_KEY_ENC_TAB if i < len(raw))[:32]
    with _WBI_LOCK:
        _WBI_CACHE["mixin_key"] = mixin
        _WBI_CACHE["fetched_at"] = now
    return mixin


def wbi_sign_params(params: dict, cookie: str = "") -> dict:
    mixin = get_wbi_mixin_key(cookie=cookie)
    signed = dict(params)
    signed["wts"] = int(time.time())
    if not mixin:
        return signed
    clean = {}
    for k in sorted(signed.keys()):
        clean[k] = re.sub(r"[!'()*]", "", str(signed[k]))
    query = urllib.parse.urlencode(clean)
    signed["w_rid"] = hashlib.md5((query + mixin).encode("utf-8")).hexdigest()
    return signed


# ===== Auth Status Verification =====

def check_auth_status(store_path: Path | None = None) -> dict:
    """Return clean dual-tier status: Tier 0 always ready; Tier 1 optional."""
    cred = load_session(store_path)
    if not cred:
        return {
            "mode": "zero_login",
            "logged_in": False,
            "expired": False,
            "uid": 0,
            "uname": "",
            "face": "",
            "storage": "Windows DPAPI 加密" if sys.platform == "win32" else "本地仅当前用户可读",
            "error": "",
        }

    try:
        ck = build_cookie_header(cred)
        nav = network.bili_get_json("https://api.bilibili.com/x/web-interface/nav", cookie=ck, timeout=8.0)
        data = nav.get("data") or {}
        if nav.get("code") == 0 and data.get("isLogin"):
            return {
                "mode": "logged_in",
                "logged_in": True,
                "expired": False,
                "uid": int(data.get("mid") or cred.get("dedeuserid") or 0),
                "uname": str(data.get("uname") or ""),
                "face": network.normalize_bili_pic(str(data.get("face") or "")),
                "storage": "Windows DPAPI 加密" if sys.platform == "win32" else "本地仅当前用户可读",
                "error": "",
            }
        return {
            "mode": "zero_login",
            "logged_in": False,
            "expired": True,
            "uid": int(cred.get("dedeuserid") or 0),
            "uname": "",
            "face": "",
            "storage": "Windows DPAPI 加密" if sys.platform == "win32" else "本地仅当前用户可读",
            "error": "登录已过期，已自动切回免登录模式",
        }
    except Exception as exc:
        return {
            "mode": "logged_in",
            "logged_in": False,
            "expired": False,
            "uid": int(cred.get("dedeuserid") or 0),
            "uname": "",
            "face": "",
            "storage": "Windows DPAPI 加密" if sys.platform == "win32" else "本地仅当前用户可读",
            "error": f"暂时连不上 B 站：{exc}",
        }


# ===== Official passport.bilibili.com QR Login =====

def _validate_qr_url(url: str) -> urllib.parse.SplitResult:
    if not isinstance(url, str) or len(url) > 4096 or not url.isascii() or any(c.isspace() for c in url):
        raise ValueError("官方二维码地址格式异常")
    u = urllib.parse.urlsplit(url)
    if (
        u.scheme != "https"
        or (u.hostname or "").lower() not in _TRUSTED_QR_HOSTS
        or u.port not in (None, 443)
        or u.username is not None
        or "\\" in url
    ):
        raise ValueError("二维码目标域名不在 B 站官方白名单内")
    return u


def start_qr_login() -> dict:
    """Generate official Bilibili web QR challenge (strict origin check, pure-Python SVG)."""
    fp = get_guest_fingerprint(force=True)
    body = network.bili_get_json(
        "https://passport.bilibili.com/x/passport-login/web/qrcode/generate",
        referer="https://passport.bilibili.com/login",
        timeout=10.0,
    )
    if body.get("code") != 0:
        raise RuntimeError(f"获取官方二维码失败：{body.get('message') or body.get('code')}")
    data = body.get("data") or {}
    qr_key = str(data.get("qrcode_key") or "").strip()
    qr_url = str(data.get("url") or "").strip()
    if not qr_key or len(qr_key) > 512:
        raise RuntimeError("官方二维码缺少凭证键")
    parsed = _validate_qr_url(qr_url)
    host_low = (parsed.hostname or "").lower()
    valid_qr_dest = (
        (host_low == "passport.bilibili.com" and parsed.path.startswith("/h5-app/"))
        or (host_low == "account.bilibili.com" and parsed.path.startswith("/h5/account-h5/auth/"))
    )
    if not valid_qr_dest:
        raise RuntimeError(f"二维码路径不符合 B 站官方规范：{host_low}{parsed.path}")

    data_uri = qr_svg.render_qr_data_uri(qr_url)
    now = time.time()
    with _QR_LOCK:
        # Prune stale sessions older than 5 minutes
        stale = [k for k, v in _ACTIVE_QR.items() if now - float(v.get("created_at", 0)) > 300]
        for k in stale:
            _ACTIVE_QR.pop(k, None)
        _ACTIVE_QR[qr_key] = {"fp": fp, "created_at": now}

    return {
        "ok": True,
        "qrcode_key": qr_key,
        "qr_url": qr_url,
        "qr_image": data_uri,
        "expires_in": 180,
    }


def poll_qr_login(qrcode_key: str, store_path: Path | None = None) -> dict:
    """Poll official passport.bilibili.com QR status and encrypt credentials locally on success.

    Always distinguishes true QR expiry (86038) from network glitches, server errors,
    and missing cookie payloads — never disguising non-86038 errors as 'expired'.
    """
    key = str(qrcode_key or "").strip()
    if not key:
        return {"ok": False, "status": "error", "code": -1, "message": "缺少二维码标识，请点刷新重新获取"}
    with _QR_LOCK:
        ticket = _ACTIVE_QR.get(key) or {"fp": get_guest_fingerprint()}
    fp = ticket.get("fp") or {}

    try:
        body, set_cookies = network.bili_get_json(
            f"https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key={urllib.parse.quote(key, safe='')}",
            cookie=build_cookie_header(fp),
            referer="https://passport.bilibili.com/login",
            timeout=10.0,
            return_headers=True,
        )
    except Exception as exc:
        return {
            "ok": False,
            "status": "network_error",
            "code": -2,
            "message": f"暂时连不上 B 站登录接口（非二维码过期）：{exc}",
        }

    top_code = body.get("code")
    if top_code is None or int(top_code) != 0:
        return {
            "ok": False,
            "status": "error",
            "code": int(top_code) if isinstance(top_code, int) else -1,
            "message": f"B 站登录接口返回异常：{body.get('message') or top_code}（非二维码过期）",
        }

    data = body.get("data") or {}
    raw_code = data.get("code")
    if raw_code is None:
        return {
            "ok": False,
            "status": "error",
            "code": -1,
            "message": "B 站返回的数据缺少状态码，请稍后重试（非二维码过期）",
        }
    code = int(raw_code)
    if code == 86101:
        return {"ok": True, "status": "waiting", "code": 86101, "message": "请用手机哔哩哔哩 App 扫一扫"}
    if code == 86090:
        return {"ok": True, "status": "scanned", "code": 86090, "message": "已扫码，请在手机上点确认登录"}
    if code == 86038:
        with _QR_LOCK:
            _ACTIVE_QR.pop(key, None)
        return {"ok": True, "status": "expired", "code": 86038, "message": "二维码已过期（超过 3 分钟或已失效），请点刷新重新获取"}
    if code != 0:
        return {
            "ok": False,
            "status": "error",
            "code": code,
            "message": f"B 站返回异常状态（code={code}）：{data.get('message') or '未知错误'}",
        }

    incoming: dict[str, str] = {
        "buvid3": str(fp.get("buvid3") or ""),
        "buvid4": str(fp.get("buvid4") or ""),
        "ac_time_value": str(data.get("refresh_token") or ""),
    }
    for header in set_cookies:
        k_raw, _, v_raw = header.split(";", 1)[0].partition("=")
        k_low = k_raw.strip().lower()
        if k_low in _COOKIE_FIELDS and v_raw.strip():
            incoming[k_low] = v_raw.strip()

    if not all(incoming.get(k) for k in ("sessdata", "bili_jct", "dedeuserid")) and data.get("url"):
        try:
            u = _validate_qr_url(str(data["url"]))
            qs = urllib.parse.parse_qs(u.query, max_num_fields=32)
            for k in ("sessdata", "bili_jct", "dedeuserid"):
                if not incoming.get(k) and len(qs.get(_COOKIE_FIELDS[k], [])) == 1:
                    v = qs[_COOKIE_FIELDS[k]][0]
                    incoming[k] = urllib.parse.quote(v, safe="") if k == "sessdata" else v
        except Exception as exc:
            return {
                "ok": False,
                "status": "error",
                "code": -3,
                "message": f"解析 B 站登录回调地址失败（非二维码过期）：{exc}",
            }

    missing = [k for k in ("sessdata", "bili_jct", "dedeuserid") if not incoming.get(k)]
    if missing:
        return {
            "ok": False,
            "status": "error",
            "code": -4,
            "message": f"B 站已确认扫码，但未返回完整登录凭据（缺少 {', '.join(missing)}），请刷新二维码重试",
        }

    try:
        save_session(incoming, store_path=store_path)
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "code": -5,
            "message": f"登录成功，但本机加密保存失败：{exc}",
        }

    with _QR_LOCK:
        _ACTIVE_QR.pop(key, None)
    status = check_auth_status(store_path=store_path)
    return {
        "ok": True,
        "status": "done",
        "code": 0,
        "message": f"已登录：{status.get('uname') or status.get('uid')}",
        "auth": status,
    }
