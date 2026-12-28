"""Stable GitHub releases only. The browser never supplies a download URL or a file path."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zipfile

from . import APP_VERSION, paths

API = "https://api.github.com/repos/Curelove/Perch/releases/latest"
BASE = "https://github.com/Curelove/Perch/releases/download/v"
ASSET = "Perch-win-x64-standalone.zip"
LOCK = threading.Lock()
PRODUCT = ("assets", "ui", "perch", "runtime", "LICENSE", "README.md", "SECURITY.md", "Perch.exe")


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,8}\.[0-9]{1,8}\.[0-9]{1,8}", value):
        raise ValueError("无效正式版号")
    return tuple(map(int, value.split(".")))


def trusted(url):
    u = urllib.parse.urlsplit(url)
    return (u.scheme == "https" and not u.username and not u.password and u.port in (None, 443)
            and (u.hostname in ("github.com", "api.github.com")
                 or (u.hostname or "").endswith(".githubusercontent.com")))


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted(newurl):
            raise ValueError("下载来源不受支持")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, timeout):
    if not trusted(url):
        raise ValueError("下载来源不受支持")
    req = urllib.request.Request(url, headers={"User-Agent": "Perch-Update", "Cache-Control": "no-cache"})
    return urllib.request.build_opener(Redirect()).open(req, timeout=timeout)


def latest():
    try:
        return api_release()
    except OSError:
        # Shared networks may exhaust the anonymous API quota. The official
        # Latest checksums bind the stable alias to one specific version.
        with fetch("https://github.com/Curelove/Perch/releases/latest/download/SHA256SUMS.txt", 10) as r:
            lines = r.read(8192).decode("ascii").splitlines()
        pairs = [line.split() for line in lines if line.strip()]
        found = [(digest, name[15:-4]) for digest, name in pairs
                 if re.fullmatch(r"Perch-win-x64-v[0-9.]+\.zip", name)]
        (sha, v), = found
        version(v)
        if not re.fullmatch("[a-f0-9]{64}", sha) or [h for h,n in pairs if n == ASSET] != [sha]:
            raise ValueError("未找到匹配的校验值")
        return v, BASE + v + "/" + ASSET, sha, None


def api_release():
    with fetch(API, 10) as r:
        release = json.loads(r.read(2_000_000))
    tag = release["tag_name"]
    if release["draft"] or release["prerelease"] or not tag.startswith("v"):
        raise ValueError("仅支持正式版")
    v = tag[1:]
    version(v)
    url = BASE + v + "/" + ASSET
    a, = [x for x in release["assets"] if x["name"] == ASSET and x["browser_download_url"] == url]
    if not re.fullmatch("sha256:[0-9a-f]{64}", a.get("digest") or "") or not 0 < a["size"] <= 512 << 20:
        raise ValueError("缺少安装包校验信息")
    return v, url, a["digest"][7:], a["size"]


def check_tree(root):
    if (root / ".git").exists() or not (root / "Perch.exe").is_file():
        raise ValueError("开发目录不支持覆盖更新")
    for item in PRODUCT:
        file = root / item
        if file.is_symlink() or file.resolve() != file:
            raise ValueError("程序目录包含链接，已取消安装")


def unpack(package, target, v):
    with zipfile.ZipFile(package) as z:
        if sum(x.file_size for x in z.infolist()) > 1024**3:
            raise ValueError("解压大小超出限制")
        seen = set()
        for entry in z.infolist():
            name = entry.filename
            parts = name.rstrip("/").split("/")
            if (len(parts) < 2 or parts[0] != "Perch" or parts[1] not in PRODUCT
                    or "\\" in name or ":" in name or name.casefold() in seen
                    or any(not p or p.rstrip(" .") != p or p in (".", "..") for p in parts)
                    or (entry.external_attr >> 16) & 0o170000 == 0o120000):
                raise ValueError("压缩包目录异常")
            seen.add(name.casefold())
        z.extractall(target)
    new = target / "Perch"
    check_tree(new)
    if not all((new / name).exists() for name in PRODUCT):
        raise ValueError("程序包不完整")
    cmd = [str(new / "runtime/python/python.exe"), "-B", "-X", "utf8", "-c",
           "import perch,perch.server,perch.app_update; print(perch.APP_VERSION)"]
    actual = subprocess.check_output(cmd, cwd=new, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW)
    if actual.decode().strip() != v:
        raise ValueError("程序包版本不符")


def prepare(root, release):
    check_tree(root)
    v, url, sha, size = release
    key = uuid.uuid4().hex
    staging = root / (".perch-update-" + key)
    staging.mkdir()
    try:
        package = staging / "update.zip"
        h = hashlib.sha256()
        with fetch(url, 40) as r, package.open("xb") as out:
            count = 0
            while chunk := r.read(262144):
                count += len(chunk)
                if count > (size or 512 << 20):
                    raise ValueError("安装包超出预期大小")
                h.update(chunk)
                out.write(chunk)
        if (size is not None and count != size) or h.hexdigest() != sha:
            raise ValueError("安装包校验未通过，已取消更新")
        unpack(package, staging, v)
        package.unlink()
        shutil.copytree(root / "runtime/python", staging / "helper")
        shutil.copyfile(root / "perch/apply_update.py", staging / "apply.py")
        return key
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def handle(request):
    with LOCK:
        filename = paths.get_data_dir() / "app-releases.json"
        try:
            state = json.loads(filename.read_text("utf-8"))
            if not isinstance(state, dict):
                raise ValueError()
            if state.get("latest"):
                version(state["latest"])
        except (ValueError, OSError):
            state = {}
        action = request.get("action")
        expected = request.get("version")
        now = time.time()
        root = paths.PROJECT_ROOT
        manual = (sys.platform != "win32" or not os.environ.get("PERCH_DESKTOP_HOST")
                  or (root / ".git").exists() or not (root / "Perch.exe").is_file())
        v = state.get("latest", "")
        if action == "off":
            state.update(off=True)
        elif action == "on":
            state.update(off=False, ignored="")
        elif action == "ignore" and not state.get("off") and expected == v and v:
            state["ignored"] = v
        elif action not in ("auto", "check", "status", "install"):
            raise ValueError("版本已变化，请重新检查")
        off = bool(state.get("off"))
        age = now - float(state.get("at", 0))
        due = not 0 <= age < (900 if state.get("error") else 21600)
        release = None
        if not off and (action in ("check", "on", "install") or (action == "auto" and due)):
            try:
                release = latest()
                v = release[0]
                state.update(latest=v, error="", at=now)
            except Exception:
                state.update(error="暂时无法从 GitHub 获取正式版，请稍后重试。", at=now)
        if action not in ("auto", "status") or release or (due and not off):
            tmp = filename.with_suffix(".tmp")
            tmp.write_text(json.dumps(state, ensure_ascii=False), "utf-8")
            os.replace(tmp, filename)
        newer = bool(v and version(v) > version(APP_VERSION))
        result = dict(ok=True, current=APP_VERSION, latest=v, newer=newer, off=off, manual=manual,
                      ignored=state.get("ignored") == v, error=state.get("error", ""))
        if action == "install":
            if manual or off:
                raise ValueError("请在 Windows 正式版设置中开启更新")
            if release is not None:
                if v != expected or not newer:
                    result["note"] = "版本已变化，请确认后再更新。"
                else:
                    try:
                        result["ready"] = prepare(root, release)
                    except ValueError:
                        raise
                    except Exception:
                        raise ValueError("下载或校验失败。请检查网络、解压位置及剩余空间，原版本未改动。") from None
        return result
