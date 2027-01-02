"""Zero-bloat native Android APK builder for Perch using local Android SDK (aapt2 + javac + d8 + zipalign + apksigner).

Automatically syncs Perch/ui/* into assets/ui/ and generates adaptive PNG launcher icons from assets/perch.ico,
then signs the APK with a persistent local keystore (.local-secrets/perch-release.jks, gitignored).
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
ANDROID_DIR = ROOT / "android"
APP_MAIN = ANDROID_DIR / "app" / "src" / "main"
BUILD_DIR = ANDROID_DIR / "build"
DIST_DIR = ROOT / "dist"
SECRETS_DIR = ROOT / ".local-secrets"

APP_VERSION = "2.2.0-beta.1"


def _detect_java_home() -> Path:
    env_java = os.environ.get("JAVA_HOME", "").strip()
    if env_java and (Path(env_java) / "bin" / "javac.exe").exists():
        return Path(env_java)
    candidates: list[Path] = []
    jdks_dir = Path.home() / ".jdks"
    if jdks_dir.exists():
        candidates.extend(sorted(jdks_dir.iterdir(), reverse=True))
    for base in (Path(r"C:\Program Files\Eclipse Adoptium"), Path(r"C:\Program Files\Java")):
        if base.exists():
            candidates.extend(sorted(base.iterdir(), reverse=True))
    for c in candidates:
        if (c / "bin" / "javac.exe").exists():
            return c
    javac_on_path = shutil.which("javac")
    if javac_on_path:
        return Path(javac_on_path).resolve().parent.parent
    raise FileNotFoundError("JDK 17+ not found. Please set JAVA_HOME.")


def _detect_android_sdk() -> Path:
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        val = os.environ.get(var, "").strip()
        if val and Path(val).exists():
            return Path(val)
    local_app = os.environ.get("LOCALAPPDATA", "")
    if local_app:
        sdk = Path(local_app) / "Android" / "Sdk"
        if sdk.exists():
            return sdk
    raise FileNotFoundError("Android SDK not found. Please set ANDROID_HOME.")


def find_toolchain() -> dict[str, Path]:
    java_home = _detect_java_home()
    sdk = _detect_android_sdk()
    platform_jar = sdk / "platforms" / "android-35" / "android.jar"
    if not platform_jar.exists():
        plats = sorted((sdk / "platforms").glob("android-*/android.jar"), reverse=True)
        if plats:
            platform_jar = plats[0]
    bt = sdk / "build-tools" / "35.0.0"
    if not bt.exists():
        bts = sorted((sdk / "build-tools").iterdir(), reverse=True)
        bt = bts[0] if bts else bt
    tools = {
        "javac": java_home / "bin" / "javac.exe",
        "keytool": java_home / "bin" / "keytool.exe",
        "android_jar": platform_jar,
        "aapt2": bt / "aapt2.exe",
        "d8": bt / "d8.bat",
        "zipalign": bt / "zipalign.exe",
        "apksigner": bt / "apksigner.bat",
    }
    for k, p in tools.items():
        if not p.exists():
            raise FileNotFoundError(f"Missing Android build tool {k}: {p}")
    return tools


def run_cmd(cmd: list[str], *, env: dict | None = None, cwd: Path | None = None) -> None:
    print("[CMD]", " ".join(str(x) for x in cmd))
    res = subprocess.run(cmd, env=env, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.stdout.strip():
        print(res.stdout.strip())
    if res.returncode != 0:
        if res.stderr.strip():
            print(res.stderr.strip(), file=sys.stderr)
        raise RuntimeError(f"Command failed (exit {res.returncode}): {cmd[0]}")


def prepare_assets_and_icons() -> None:
    # 1. Sync shared responsive UI files
    ui_dst = APP_MAIN / "assets" / "ui"
    if ui_dst.exists():
        shutil.rmtree(ui_dst)
    shutil.copytree(ROOT / "ui", ui_dst)

    # 2. Render crisp launcher icons from assets/perch.ico
    ico_path = ROOT / "assets" / "perch.ico"
    img = Image.open(ico_path).convert("RGBA")
    for folder, size in (("mipmap-hdpi", 72), ("mipmap-xhdpi", 96), ("mipmap-xxhdpi", 144), ("mipmap-xxxhdpi", 192)):
        d = APP_MAIN / "res" / folder
        d.mkdir(parents=True, exist_ok=True)
        img.resize((size, size), Image.Resampling.LANCZOS).save(d / "ic_launcher.png")


def ensure_keystore(keytool: Path) -> Path:
    SECRETS_DIR.mkdir(parents=True, exist_ok=True)
    ks = SECRETS_DIR / "perch-release.jks"
    if ks.exists():
        return ks
    run_cmd([
        str(keytool), "-genkeypair", "-v",
        "-keystore", str(ks),
        "-alias", "perch",
        "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000",
        "-storepass", "perch_local_ks_2026",
        "-keypass", "perch_local_ks_2026",
        "-dname", "CN=Perch, OU=OpenSource, O=Perch, L=Local, ST=Local, C=CN",
    ])
    return ks


def build_apk() -> Path:
    tools = find_toolchain()
    env = os.environ.copy()
    env["JAVA_HOME"] = str(tools["javac"].parent.parent)
    env["PATH"] = f"{tools['javac'].parent};{env.get('PATH', '')}"

    prepare_assets_and_icons()
    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    (BUILD_DIR / "res_flat").mkdir(parents=True)
    (BUILD_DIR / "gen").mkdir(parents=True)
    (BUILD_DIR / "classes").mkdir(parents=True)
    (BUILD_DIR / "dex").mkdir(parents=True)
    DIST_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Compile Android resources
    res_zip = BUILD_DIR / "res_compiled.zip"
    run_cmd([str(tools["aapt2"]), "compile", "--dir", str(APP_MAIN / "res"), "-o", str(res_zip)], env=env)

    # 2. Link resources + assets + Manifest -> base APK + R.java
    unsigned_apk = BUILD_DIR / "perch-unaligned.apk"
    run_cmd([
        str(tools["aapt2"]), "link",
        "-I", str(tools["android_jar"]),
        "--manifest", str(APP_MAIN / "AndroidManifest.xml"),
        "-A", str(APP_MAIN / "assets"),
        "--java", str(BUILD_DIR / "gen"),
        "-o", str(unsigned_apk),
        str(res_zip),
    ], env=env)

    # 3. Compile Java 17 sources (targeting Java 11 bytecode for Android D8)
    java_files = sorted(str(p) for p in (APP_MAIN / "java").rglob("*.java"))
    java_files += sorted(str(p) for p in (BUILD_DIR / "gen").rglob("*.java"))
    run_cmd([
        str(tools["javac"]),
        "--release", "11",
        "-encoding", "UTF-8",
        "-classpath", str(tools["android_jar"]),
        "-d", str(BUILD_DIR / "classes"),
        *java_files,
    ], env=env)

    # 4. Dex with d8
    class_files = sorted(str(p) for p in (BUILD_DIR / "classes").rglob("*.class"))
    run_cmd([
        str(tools["d8"]),
        "--min-api", "26",
        "--lib", str(tools["android_jar"]),
        "--output", str(BUILD_DIR / "dex"),
        *class_files,
    ], env=env)

    # 5. Inject classes.dex into APK
    dex_file = BUILD_DIR / "dex" / "classes.dex"
    with zipfile.ZipFile(unsigned_apk, "a", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(dex_file, arcname="classes.dex")

    # 6. Zipalign + Sign with persistent keystore
    aligned_apk = BUILD_DIR / "perch-aligned.apk"
    run_cmd([str(tools["zipalign"]), "-f", "-p", "4", str(unsigned_apk), str(aligned_apk)], env=env)

    ks = ensure_keystore(tools["keytool"])
    final_apk = DIST_DIR / f"Perch-android-v{APP_VERSION}.apk"
    run_cmd([
        str(tools["apksigner"]), "sign",
        "--ks", str(ks),
        "--ks-key-alias", "perch",
        "--ks-pass", "pass:perch_local_ks_2026",
        "--key-pass", "pass:perch_local_ks_2026",
        "--out", str(final_apk),
        str(aligned_apk),
    ], env=env)
    run_cmd([str(tools["apksigner"]), "verify", "--verbose", str(final_apk)], env=env)

    sha = hashlib.sha256(final_apk.read_bytes()).hexdigest()
    print(f"[Perch-Android] Built {final_apk} ({final_apk.stat().st_size / 1024:.1f} KB) sha256={sha}")
    return final_apk


if __name__ == "__main__":
    build_apk()
