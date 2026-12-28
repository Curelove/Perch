"""One-command Beta -> Stable promoter for Perch (per release_automation_playbook.md §2.5).

Usage:
    python -X utf8 scripts/promote_beta.py           # dry-run preview
    python -X utf8 scripts/promote_beta.py --apply   # promote version, rebuild, commit, tag, push & publish Latest Release
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
INIT_PY = ROOT / "perch" / "__init__.py"
BUILD_APK_PY = ROOT / "android" / "build_apk.py"
MANIFEST_XML = ROOT / "android" / "app" / "src" / "main" / "AndroidManifest.xml"
HTTP_JAVA = ROOT / "android/app/src/main/java/io/github/curelove/perch/LocalHttpServer.java"
DESKTOP_PROJECT = ROOT / "desktop/PerchHost.csproj"
README_MD = ROOT / "README.md"
DIST_DIR = ROOT / "dist"


def read_current_version() -> str:
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', INIT_PY.read_text(encoding="utf-8"))
    if not m:
        raise RuntimeError("Cannot find APP_VERSION in perch/__init__.py")
    return m.group(1)


def run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    print("[RUN]", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT), text=True, encoding="utf-8", errors="replace")
    if check and res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}")
    return res


def sync_platform_versions(current: str, stable: str) -> None:
    manifest = MANIFEST_XML.read_text(encoding="utf-8")
    code = re.search(r'android:versionCode="(\d+)"', manifest)
    if not code or f'android:versionName="{current}"' not in manifest:
        raise RuntimeError("Check Android versionName and versionCode before promotion")
    updated = manifest.replace(f'android:versionName="{current}"', f'android:versionName="{stable}"')
    updated = updated.replace(code.group(), f'android:versionCode="{int(code[1])+1}"')
    MANIFEST_XML.write_text(updated, encoding="utf-8")
    for path in (HTTP_JAVA, DESKTOP_PROJECT):
        src = path.read_text(encoding="utf-8")
        if current in src:
            path.write_text(src.replace(current, stable), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Promote Perch Beta release to Stable Latest")
    parser.add_argument("--apply", action="store_true", help="Actually apply edits, rebuild, push & publish Latest Release")
    args = parser.parse_args()

    cur_ver = read_current_version()
    if "-" not in cur_ver:
        print(f"[INFO] Current version {cur_ver} is already a stable version.")
        return 0
    stable_ver = cur_ver.split("-", 1)[0]
    beta_tag = f"v{cur_ver}"
    stable_tag = f"v{stable_ver}"

    print(f"[PLAN] Promote {beta_tag} -> {stable_tag}")
    if not args.apply:
        print("[DRY-RUN] Re-run with --apply to execute full promotion.")
        return 0

    # 1. Update version strings
    sync_platform_versions(cur_ver, stable_ver)
    INIT_PY.write_text(INIT_PY.read_text(encoding="utf-8").replace(f'"{cur_ver}"', f'"{stable_ver}"'), encoding="utf-8")
    BUILD_APK_PY.write_text(BUILD_APK_PY.read_text(encoding="utf-8").replace(f'"{cur_ver}"', f'"{stable_ver}"'), encoding="utf-8")

    # 2. Switch README download links from beta tag to latest stable
    readme = README_MD.read_text(encoding="utf-8")
    readme = readme.replace(f"release-v{cur_ver.replace('-', '--')}", f"release-{stable_tag}")
    readme = readme.replace(f"/releases/tag/{beta_tag}", "/releases/latest")
    readme = readme.replace(f"/releases/download/{beta_tag}/Perch-win-x64-standalone.zip", "/releases/latest/download/Perch-win-x64-standalone.zip")
    readme = readme.replace(f"/releases/download/{beta_tag}/Perch-android-{beta_tag}.apk", f"/releases/latest/download/Perch-android-{stable_tag}.apk")
    readme = readme.replace(f"/releases/download/{beta_tag}/SHA256SUMS.txt", "/releases/latest/download/SHA256SUMS.txt")
    readme = readme.replace("直接下载（Beta 测试版 · 开箱即用）", "直接下载（正式版 · 开箱即用）")
    readme = readme.replace(f"`{beta_tag}` 公开测试版", f"`{stable_tag}` 正式版")
    README_MD.write_text(readme, encoding="utf-8")

    # 3. Copy beta release notes to stable release notes
    beta_notes = ROOT / "docs" / "releases" / f"{beta_tag}.md"
    stable_notes = ROOT / "docs" / "releases" / f"{stable_tag}.md"
    if beta_notes.exists():
        nt = beta_notes.read_text(encoding="utf-8")
        nt = nt.replace(f"{beta_tag} (Beta 测试版)", f"{stable_tag} 正式版")
        nt = nt.replace(beta_tag, stable_tag).replace(cur_ver, stable_ver)
        nt = re.sub(r"> 本版本为公开 Beta 预发布版.*\n?", "", nt)
        stable_notes.write_text(nt, encoding="utf-8")

    # 4. Run tests & rebuild Windows standalone ZIP + Android APK + SHA256SUMS.txt
    run([sys.executable, "-X", "utf8", "tests/test_perch_core.py"])
    run([sys.executable, "-X", "utf8", "packaging/build_portable.py", "--self-contained"])
    run([sys.executable, "-X", "utf8", "android/build_apk.py"])

    windows_versioned = DIST_DIR / f"Perch-win-x64-{stable_tag}.zip"
    shutil.copyfile(DIST_DIR / "Perch-win-x64-standalone.zip", windows_versioned)
    assets = [
        windows_versioned,
        DIST_DIR / "Perch-win-x64-standalone.zip",
        DIST_DIR / f"Perch-android-{stable_tag}.apk",
    ]
    sums = [f"{hashlib.sha256(a.read_bytes()).hexdigest()}  {a.name}" for a in assets]
    sums_path = DIST_DIR / "SHA256SUMS.txt"
    sums_path.write_text("\n".join(sums) + "\n", encoding="ascii")

    # 5. Commit, tag, push & publish Latest GitHub Release
    run(["git", "add", "perch/__init__.py", "android/build_apk.py", "android/app/src/main/AndroidManifest.xml", str(HTTP_JAVA), str(DESKTOP_PROJECT), "README.md", f"docs/releases/{stable_tag}.md"])
    run(["git", "commit", "-m", f"release: promote {stable_tag} from {beta_tag}"])
    run(["git", "push", "origin", "HEAD"])
    # Create the tag with the release, so a tag-triggered build cannot race the signed APK.
    target = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()

    gh_exe = r"C:\Program Files\GitHub CLI\gh.exe"
    run([
        gh_exe, "release", "create", stable_tag,
        *[str(a) for a in assets], str(sums_path),
        "--title", f"Perch {stable_tag}",
        "--notes-file", str(stable_notes),
        "--latest", "--target", target,
    ])
    print(f"[DONE] Promoted {stable_tag} as Latest Release! Please run §5 online verification.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
