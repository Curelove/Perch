"""Build a zero-dependency Windows portable ZIP for Perch:
- Compiles desktop/PerchHost.csproj -> Perch.exe (with embedded assets/perch.ico)
- Downloads & embeds official python-3.12.x-embed-amd64.zip into runtime/python/
- Copies perch/, ui/, assets/, LICENSE, README.md, SECURITY.md
- Writes portable.flag (optional) and zips everything cleanly into dist/Perch-win-x64-portable.zip
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist"
EMBED_PY_VERSION = "3.12.9"
EMBED_PY_URL = f"https://www.python.org/ftp/python/{EMBED_PY_VERSION}/python-{EMBED_PY_VERSION}-embed-amd64.zip"


def ensure_embedded_python(cache_zip: Path) -> Path:
    cache_zip.parent.mkdir(parents=True, exist_ok=True)
    if cache_zip.exists() and cache_zip.stat().st_size > 5_000_000:
        return cache_zip
    print(f"[Perch] Downloading official embedded Python {EMBED_PY_VERSION} ...")
    req = urllib.request.Request(EMBED_PY_URL, headers={"User-Agent": "PerchBuilder/2.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = resp.read()
    tmp = cache_zip.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(cache_zip)
    print(f"[Perch] Downloaded {cache_zip.name} ({len(data) / 1024 / 1024:.1f} MB)")
    return cache_zip


def patch_embed_pth(py_dir: Path) -> None:
    """Allow embedded Python to import project root modules (`..\\..` from runtime\\python) cleanly."""
    for pth in py_dir.glob("python*._pth"):
        lines = [ln for ln in pth.read_text(encoding="utf-8").splitlines() if ln.strip() != "../.."]
        if r"..\.." not in lines:
            lines.insert(0, r"..\..")
        pth.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_host_exe(out_dir: Path, self_contained: bool) -> Path:
    csproj = ROOT / "desktop" / "PerchHost.csproj"
    ico = ROOT / "assets" / "perch.ico"
    cmd = [
        "dotnet",
        "publish",
        str(csproj),
        "-c",
        "Release",
        "-r",
        "win-x64",
        "--self-contained",
        "true" if self_contained else "false",
        "-p:PublishSingleFile=true",
        "-p:IncludeNativeLibrariesForSelfExtract=true",
        f"-p:CustomIconPath={ico}",
        "-o",
        str(out_dir),
    ]
    print("[Perch] Building Windows Tray Host:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT), check=False)
    if res.returncode != 0:
        raise RuntimeError("dotnet publish failed")
    exe = out_dir / "Perch.exe"
    if not exe.exists():
        raise FileNotFoundError(f"Missing built exe: {exe}")
    return exe


def build_portable(self_contained: bool = False, portable_flag: bool = False) -> Path:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    stage = DIST_DIR / "Perch-win-x64"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    host_tmp = DIST_DIR / "_host_tmp"
    if host_tmp.exists():
        shutil.rmtree(host_tmp)
    exe = build_host_exe(host_tmp, self_contained=self_contained)
    shutil.copy2(exe, stage / "Perch.exe")
    shutil.rmtree(host_tmp, ignore_errors=True)

    # Bundle embedded Python 3.12 (zero Python install needed on target Windows PC!)
    py_zip = ensure_embedded_python(DIST_DIR / f"python-{EMBED_PY_VERSION}-embed-amd64.zip")
    py_dst = stage / "runtime" / "python"
    py_dst.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(py_zip, "r") as zf:
        zf.extractall(py_dst)
    patch_embed_pth(py_dst)

    # Copy pure stdlib backend, frontend, assets, docs
    shutil.copytree(
        ROOT / "perch",
        stage / "perch",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    shutil.copytree(ROOT / "ui", stage / "ui")
    shutil.copytree(ROOT / "assets", stage / "assets")
    for doc in ("LICENSE", "README.md", "SECURITY.md"):
        p = ROOT / doc
        if p.exists():
            shutil.copy2(p, stage / doc)
    if portable_flag:
        (stage / "portable.flag").write_text("Perch portable data mode\n", encoding="utf-8")

    # Smoke-test the bundled embedded Python directly!
    smoke = subprocess.run(
        [str(py_dst / "python.exe"), "-B", "-X", "utf8", "-c", "import perch; from perch import server, notifiers; print('EMBED_OK', perch.APP_VERSION)"],
        cwd=str(stage),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if smoke.returncode != 0 or "EMBED_OK" not in smoke.stdout:
        raise RuntimeError(f"Embedded Python smoke test failed:\n{smoke.stdout}\n{smoke.stderr}")
    print("[Perch]", smoke.stdout.strip())

    suffix = "standalone" if self_contained else "portable"
    zip_path = DIST_DIR / f"Perch-win-x64-{suffix}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file in sorted(stage.rglob("*")):
            if file.is_file() and "__pycache__" not in file.parts and file.suffix != ".pyc":
                zf.write(file, arcname=f"Perch/{file.relative_to(stage).as_posix()}")

    sha = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    print(f"[Perch] Built {zip_path} ({zip_path.stat().st_size / 1024 / 1024:.2f} MB) sha256={sha}")
    return zip_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Perch Windows portable bundle")
    parser.add_argument("--self-contained", action="store_true", help="Include self-contained .NET runtime in Perch.exe")
    parser.add_argument("--portable-flag", action="store_true", help="Store SQLite data next to Perch.exe")
    args = parser.parse_args()
    build_portable(self_contained=args.self_contained, portable_flag=args.portable_flag)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
