"""Cross-platform path & portable data directory resolution (zero hard-coded user paths)."""

from __future__ import annotations

import os
from pathlib import Path
import sys

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE_DIR.parent
UI_DIR = PROJECT_ROOT / "ui"


def _default_user_data_dir() -> Path:
    env_dir = os.environ.get("PERCH_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    # Portable mode: if portable.flag sits next to the app root, store non-secret data locally.
    if (PROJECT_ROOT / "portable.flag").exists():
        return (PROJECT_ROOT / "data").resolve()

    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (Path(local_app) / "Perch").resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "Perch").resolve()
    xdg = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return (Path(xdg) / "perch").resolve()


def _default_secret_dir() -> Path:
    env_dir = os.environ.get("PERCH_SECRET_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    # Keep encrypted credentials outside portable/project folders so zipping/syncing never leaks cookies.
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return (Path(local_app) / "Perch" / "secrets").resolve()
    return (_default_user_data_dir() / "secrets").resolve()


def get_data_dir() -> Path:
    d = _default_user_data_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_db_path() -> Path:
    return get_data_dir() / "perch.db"


def get_cache_dir() -> Path:
    d = get_data_dir() / "image_cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_secret_dir() -> Path:
    d = _default_secret_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_auth_store_path() -> Path:
    ext = "dpapi" if sys.platform == "win32" else "json"
    return get_secret_dir() / f"bili_auth.{ext}"


def get_weixin_store_path() -> Path:
    ext = "dpapi" if sys.platform == "win32" else "json"
    return get_secret_dir() / f"weixin_ilink.{ext}"
