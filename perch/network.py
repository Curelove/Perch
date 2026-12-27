"""Clean network layer: standard system network by default, optional Windows direct-CN bypass or custom proxy.

Strictly read-only GET helpers for Bilibili domains. Never mutates host proxy settings.
"""

from __future__ import annotations

import json
import re
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/134.0.0.0 Safari/537.36"
)

ALLOWED_BILI_HOSTS = (
    "api.bilibili.com",
    "passport.bilibili.com",
    "www.bilibili.com",
    "space.bilibili.com",
    "t.bilibili.com",
    "b23.tv",
    "bili2233.cn",
    "api.vc.bilibili.com",
)

ALLOWED_IMAGE_SUFFIXES = (
    ".hdslb.com",
    ".bilibili.com",
)

BILI_HOST_SUFFIXES = (
    ".bilibili.com",
    "bilibili.com",
    ".bilivideo.com",
    ".hdslb.com",
    ".biliapi.net",
    "b23.tv",
    ".b23.tv",
    "bili2233.cn",
    ".bili2233.cn",
)

_NET_LOCK = threading.Lock()
_NET_MODE = "system"  # system | direct_cn | custom_proxy
_CUSTOM_PROXY = ""
_DIRECT_PATCHED = False
_PHYSICAL_NIC_INDEX = 0
_DNS_LOCK = threading.Lock()
_DNS_CACHE: dict[str, tuple[str, float]] = {}

_ORIG_SOCKET = socket.socket
_ORIG_GETADDRINFO = socket.getaddrinfo
_DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_SYSTEM_OPENER = urllib.request.build_opener()


class RateLimitError(RuntimeError):
    """Raised when Bilibili returns anti-bot / rate-limit signals (-352, -412, HTTP 412/429)."""

    def __init__(self, message: str, code: int = 412):
        super().__init__(message)
        self.code = code


def is_allowed_bili_url(url: str, *, allow_images: bool = False) -> bool:
    u = urllib.parse.urlsplit(str(url or "").strip())
    if u.scheme not in ("https", "http"):
        return False
    host = (u.hostname or "").lower()
    if not host:
        return False
    if host in ALLOWED_BILI_HOSTS or host.endswith(".bilibili.com"):
        return True
    if allow_images and any(host.endswith(s) for s in ALLOWED_IMAGE_SUFFIXES):
        return True
    return False


def detect_physical_nic_index(fallback: int = 0) -> int:
    """Windows-only: detect lowest-metric connected physical NIC to bypass Clash/TUN virtual NICs."""
    if sys.platform != "win32":
        return fallback
    try:
        out = subprocess.check_output(
            ["netsh", "interface", "ipv4", "show", "interfaces"],
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            creationflags=0x08000000,
        )
        candidates: list[tuple[int, int, str]] = []
        for line in out.splitlines():
            m = re.match(
                r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(connected|已连接)\s+(.+?)\s*$",
                line,
                re.IGNORECASE,
            )
            if not m:
                continue
            idx = int(m.group(1))
            metric = int(m.group(2))
            name = m.group(5).strip()
            if re.search(
                r"Meta|Loopback|VPN|tun|tap|vEthernet|Clash|Sing|Wintun|Mihomo",
                name,
                re.IGNORECASE,
            ):
                continue
            candidates.append((metric, idx, name))
        if candidates:
            candidates.sort(key=lambda x: x[0])
            return candidates[0][1]
    except Exception:
        pass
    return fallback


class _PhysicalNicSocket(_ORIG_SOCKET):
    def _bind_physical_if(self, address):
        if (
            _NET_MODE == "direct_cn"
            and isinstance(address, tuple)
            and len(address) >= 2
        ):
            host_str = str(address[0])
            if (
                not host_str.startswith("127.")
                and host_str != "::1"
                and host_str != "localhost"
                and _PHYSICAL_NIC_INDEX > 0
            ):
                try:
                    self.setsockopt(
                        socket.IPPROTO_IP,
                        31,  # IP_UNICAST_IF on Windows
                        struct.pack("!I", _PHYSICAL_NIC_INDEX),
                    )
                except Exception:
                    pass

    def connect(self, address):
        self._bind_physical_if(address)
        return super().connect(address)

    def connect_ex(self, address):
        self._bind_physical_if(address)
        return super().connect_ex(address)


def _quick_tls_probe_ipv4(ip: str, host: str, timeout: float = 0.6) -> bool:
    s = None
    try:
        s = _PhysicalNicSocket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((ip, 443))
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(s, server_hostname=host):
            return True
    except Exception:
        try:
            if s:
                s.close()
        except Exception:
            pass
        return False


def _resolve_domestic_bili_ipv4(host: str) -> str:
    now = time.time()
    with _DNS_LOCK:
        cached = _DNS_CACHE.get(host)
        if cached and now - cached[1] < 1800:
            return cached[0]

    if isinstance(host, str) and any(host.endswith(suf) for suf in BILI_HOST_SUFFIXES):
        try:
            with _DIRECT_OPENER.open(
                f"https://223.5.5.5/resolve?name={urllib.parse.quote(host)}&type=A",
                timeout=3,
            ) as r:
                d = json.loads(r.read().decode("utf-8", errors="replace"))
            candidates: list[str] = []
            for ans in d.get("Answer", []):
                if ans.get("type") == 1 and ans.get("data"):
                    ip = str(ans["data"])
                    if not ip.startswith("198.18.") and ip not in candidates:
                        candidates.append(ip)
            chosen = ""
            for ip in candidates[:5]:
                if _quick_tls_probe_ipv4(ip, host):
                    chosen = ip
                    break
            if not chosen and candidates:
                chosen = candidates[0]
            if chosen:
                with _DNS_LOCK:
                    _DNS_CACHE[host] = (chosen, now)
                return chosen
        except Exception:
            pass
    return host


def _patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if (
        _NET_MODE == "direct_cn"
        and isinstance(host, str)
        and any(host.endswith(suf) for suf in BILI_HOST_SUFFIXES)
    ):
        real_host = _resolve_domestic_bili_ipv4(host)
        return _ORIG_GETADDRINFO(real_host, port, socket.AF_INET, type, proto, flags)
    return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)


def configure_network(mode: str = "system", custom_proxy: str = "") -> dict:
    """Configure runtime network strategy without modifying any host OS settings."""
    global _NET_MODE, _CUSTOM_PROXY, _DIRECT_PATCHED, _PHYSICAL_NIC_INDEX
    clean_mode = mode if mode in ("system", "direct_cn", "custom_proxy") else "system"
    if clean_mode == "direct_cn" and sys.platform != "win32":
        clean_mode = "system"

    with _NET_LOCK:
        _NET_MODE = clean_mode
        _CUSTOM_PROXY = str(custom_proxy or "").strip()
        if clean_mode == "direct_cn":
            if _PHYSICAL_NIC_INDEX <= 0:
                _PHYSICAL_NIC_INDEX = detect_physical_nic_index(0)
            if not _DIRECT_PATCHED:
                socket.socket = _PhysicalNicSocket
                socket.getaddrinfo = _patched_getaddrinfo
                _DIRECT_PATCHED = True
    return {
        "mode": _NET_MODE,
        "custom_proxy": _CUSTOM_PROXY,
        "physical_nic_index": _PHYSICAL_NIC_INDEX,
    }


def get_network_state() -> dict:
    return {
        "mode": _NET_MODE,
        "custom_proxy": _CUSTOM_PROXY,
        "physical_nic_index": _PHYSICAL_NIC_INDEX,
        "direct_cn_supported": sys.platform == "win32",
    }


def _get_opener() -> urllib.request.OpenerDirector:
    mode = _NET_MODE
    proxy = _CUSTOM_PROXY
    if mode == "direct_cn":
        return _DIRECT_OPENER
    if mode == "custom_proxy" and proxy:
        return urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    return _SYSTEM_OPENER


def bili_get_json(
    url: str,
    *,
    cookie: str = "",
    referer: str = "https://www.bilibili.com/",
    timeout: float = 12.0,
    return_headers: bool = False,
):
    """Strictly read-only HTTP GET to allowlisted Bilibili JSON endpoints."""
    if not is_allowed_bili_url(url):
        raise ValueError(f"Blocked non-Bilibili URL: {url}")

    headers = {
        "User-Agent": UA,
        "Referer": referer,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }
    if cookie:
        headers["Cookie"] = cookie

    req = urllib.request.Request(url, headers=headers, method="GET")
    opener = _get_opener()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(2_500_000).decode("utf-8", errors="replace")
            payload = json.loads(raw)
            if return_headers:
                set_cookies = resp.headers.get_all("Set-Cookie") or []
                return payload, set_cookies
            return payload
    except urllib.error.HTTPError as exc:
        if exc.code in (412, 429):
            raise RateLimitError(f"B站触发频率限制 (HTTP {exc.code})", code=exc.code) from exc
        raise


def bili_get_bytes(
    url: str,
    *,
    referer: str = "https://www.bilibili.com/",
    timeout: float = 12.0,
    max_bytes: int = 8_000_000,
) -> tuple[bytes, str]:
    """Strictly read-only HTTP GET for Bilibili covers & comment images."""
    if not is_allowed_bili_url(url, allow_images=True):
        raise ValueError(f"Blocked non-Bilibili image URL: {url}")
    headers = {"User-Agent": UA, "Referer": referer}
    req = urllib.request.Request(url, headers=headers, method="GET")
    with _get_opener().open(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "image/jpeg")
        return resp.read(max_bytes), ctype


def resolve_redirect_url(short_url: str, timeout: float = 10.0) -> str:
    """Resolve b23.tv / bili2233.cn short URLs via read-only GET."""
    if not is_allowed_bili_url(short_url):
        raise ValueError("仅支持解析 B 站短链")
    req = urllib.request.Request(short_url, headers={"User-Agent": UA}, method="GET")
    with _get_opener().open(req, timeout=timeout) as resp:
        return resp.geturl()


def normalize_bili_pic(raw_url: str) -> str:
    u = str(raw_url or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("http://"):
        return "https://" + u[7:]
    return u
