"""One-command Beta -> Stable promoter for Perch (per release_automation_playbook.md §2.5).

Supports both the `dev -> main` dual-branch workflow (merge dev to main, promote
version, publish Latest Release, sync main back to dev) and legacy single-`main`
repositories.

Usage:
    python -X utf8 scripts/promote_beta.py           # dry-run preview (read-only)
    python -X utf8 scripts/promote_beta.py --apply   # promote version, rebuild, push & publish Latest Release
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re
import shutil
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


def extract_version_from_init(text: str) -> str:
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
    if not m:
        raise RuntimeError("Cannot find APP_VERSION in perch/__init__.py")
    return m.group(1).strip()


def read_current_version() -> str:
    return extract_version_from_init(INIT_PY.read_text(encoding="utf-8"))


def is_prerelease(ver: str) -> bool:
    return bool(re.match(r"^\d+\.\d+\.\d+-[0-9A-Za-z.-]+$", (ver or "").strip()))


def compute_stable_version(ver: str) -> str:
    clean = (ver or "").strip()
    if not is_prerelease(clean):
        raise RuntimeError(f"Version ({clean}) is not a prerelease (expected X.Y.Z-beta.N).")
    return clean.split("-", 1)[0]


def plan_branch_promotion(
    current_branch: str,
    current_version: str,
    *,
    dev_version: str = "",
    main_branch: str = "main",
    dev_branch: str = "dev",
    local_branches: list[str] | tuple[str, ...] = (),
) -> dict:
    cur = (current_branch or "").strip()
    branches = set(local_branches)
    has_main = main_branch in branches
    has_dev = dev_branch in branches

    if cur == dev_branch:
        if not has_main:
            raise RuntimeError(f'Target main branch "{main_branch}" does not exist locally.')
        if not is_prerelease(current_version):
            raise RuntimeError(f'Current version ({current_version}) on "{dev_branch}" is not a prerelease.')
        return {
            "mode": "dev-to-main",
            "source_branch": dev_branch,
            "target_branch": main_branch,
            "beta_version": current_version,
            "stable_version": compute_stable_version(current_version),
            "needs_checkout_main": True,
            "needs_merge_dev": True,
            "sync_dev_after": True,
            "return_branch": dev_branch,
        }

    if cur == main_branch:
        if is_prerelease(current_version):
            return {
                "mode": "single-main",
                "source_branch": main_branch,
                "target_branch": main_branch,
                "beta_version": current_version,
                "stable_version": compute_stable_version(current_version),
                "needs_checkout_main": False,
                "needs_merge_dev": False,
                "sync_dev_after": has_dev,
                "return_branch": main_branch,
            }
        if has_dev and is_prerelease(dev_version):
            return {
                "mode": "dev-to-main",
                "source_branch": dev_branch,
                "target_branch": main_branch,
                "beta_version": dev_version,
                "stable_version": compute_stable_version(dev_version),
                "needs_checkout_main": False,
                "needs_merge_dev": True,
                "sync_dev_after": True,
                "return_branch": main_branch,
            }
        return {
            "mode": "noop",
            "source_branch": main_branch,
            "target_branch": main_branch,
            "beta_version": "",
            "stable_version": current_version,
            "needs_checkout_main": False,
            "needs_merge_dev": False,
            "sync_dev_after": False,
            "return_branch": main_branch,
        }

    raise RuntimeError(
        f'Refusing to promote from branch "{cur or "(detached HEAD)"}". Switch to "{dev_branch}" or "{main_branch}" first.'
    )


def git_out(args: list[str], *, cwd: Path = ROOT) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return res.stdout.strip()


def run(cmd: list[str], *, check: bool = True) -> subprocess.CompletedProcess:
    print("[RUN]", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT), text=True, encoding="utf-8", errors="replace")
    if check and res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}")
    return res


def list_local_branches(cwd: Path = ROOT) -> list[str]:
    out = git_out(["for-each-ref", "--format=%(refname:short)", "refs/heads"], cwd=cwd)
    return [line.strip() for line in out.splitlines() if line.strip()]


def read_version_from_ref(ref_name: str, cwd: Path = ROOT) -> str:
    try:
        raw = git_out(["show", f"{ref_name}:perch/__init__.py"], cwd=cwd)
        return extract_version_from_init(raw)
    except Exception:
        return ""


def has_remote(name: str = "origin", cwd: Path = ROOT) -> bool:
    try:
        return name in git_out(["remote"], cwd=cwd).splitlines()
    except Exception:
        return False


def has_remote_branch(remote_name: str, branch_name: str, cwd: Path = ROOT) -> bool:
    res = subprocess.run(
        ["git", "show-ref", "--verify", "--quiet", f"refs/remotes/{remote_name}/{branch_name}"],
        cwd=str(cwd),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


def is_ancestor(maybe_ancestor: str, descendant: str, cwd: Path = ROOT) -> bool:
    res = subprocess.run(
        ["git", "merge-base", "--is-ancestor", maybe_ancestor, descendant],
        cwd=str(cwd),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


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
    parser.add_argument("--main-branch", default="main", help="Stable release branch name (default: main)")
    parser.add_argument("--dev-branch", default="dev", help="Development & beta branch name (default: dev)")
    parser.add_argument("--no-sync-dev", action="store_true", help="Skip syncing main back into dev after promotion")
    parser.add_argument("--allow-dirty", action="store_true", help="Allow running with uncommitted/untracked files")
    args = parser.parse_args()

    cur_ver = read_current_version()
    current_branch = git_out(["rev-parse", "--abbrev-ref", "HEAD"])
    local_branches = list_local_branches()
    dev_ver = read_version_from_ref(args.dev_branch) if (args.dev_branch in local_branches and current_branch != args.dev_branch) else ""

    plan = plan_branch_promotion(
        current_branch,
        cur_ver,
        dev_version=dev_ver,
        main_branch=args.main_branch,
        dev_branch=args.dev_branch,
        local_branches=local_branches,
    )

    if plan["mode"] == "noop":
        print(f"[INFO] Current version {cur_ver} is already a stable version (no prerelease pending on {args.dev_branch}).")
        return 0

    beta_ver = plan["beta_version"]
    stable_ver = plan["stable_version"]
    beta_tag = f"v{beta_ver}"
    stable_tag = f"v{stable_ver}"
    sync_dev_after = plan["sync_dev_after"] and not args.no_sync_dev

    print(f"[PLAN] Promote {beta_tag} -> {stable_tag} [mode={plan['mode']}]")
    print(f"       Branch flow : {plan['source_branch']} -> {plan['target_branch']}" + (" (merge --no-ff)" if plan["needs_merge_dev"] else " (in-place)"))
    print(f"       Sync back   : {f'{args.main_branch} -> {args.dev_branch}' if sync_dev_after else 'no'}")
    if not args.apply:
        print("[DRY-RUN] Re-run with --apply to execute full promotion.")
        return 0

    if not args.allow_dirty:
        dirty = git_out(["status", "--porcelain"])
        if dirty:
            raise RuntimeError(f"Working tree is not clean. Commit or stash changes first (or pass --allow-dirty):\n{dirty}")

    remote_origin = has_remote("origin")

    # 0. Dual-branch preparation: merge dev -> main before bumping to stable
    if plan["needs_merge_dev"]:
        if remote_origin:
            run(["git", "push", "origin", args.dev_branch])
        if plan["needs_checkout_main"]:
            run(["git", "checkout", args.main_branch])
        if remote_origin and has_remote_branch("origin", args.main_branch):
            run(["git", "pull", "--ff-only", "origin", args.main_branch])
        if not is_ancestor(args.dev_branch, "HEAD"):
            res = run(
                ["git", "merge", "--no-ff", args.dev_branch, "-m", f"merge: promote {args.dev_branch} for {stable_tag}"],
                check=False,
            )
            if res.returncode != 0:
                raise RuntimeError(
                    f'Failed to merge "{args.dev_branch}" into "{args.main_branch}". Resolve conflicts (or run "git merge --abort") and retry.'
                )

    # 1. Update version strings
    sync_platform_versions(beta_ver, stable_ver)
    INIT_PY.write_text(INIT_PY.read_text(encoding="utf-8").replace(f'"{beta_ver}"', f'"{stable_ver}"'), encoding="utf-8")
    BUILD_APK_PY.write_text(BUILD_APK_PY.read_text(encoding="utf-8").replace(f'"{beta_ver}"', f'"{stable_ver}"'), encoding="utf-8")

    # 2. Switch README download links from beta tag to latest stable
    readme = README_MD.read_text(encoding="utf-8")
    readme = readme.replace(f"release-v{beta_ver.replace('-', '--')}", f"release-{stable_tag}")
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
        nt = nt.replace(beta_tag, stable_tag).replace(beta_ver, stable_ver)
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
    stage_files = [
        "perch/__init__.py",
        "android/build_apk.py",
        "android/app/src/main/AndroidManifest.xml",
        str(HTTP_JAVA),
        str(DESKTOP_PROJECT),
        "README.md",
    ]
    if stable_notes.exists():
        stage_files.append(f"docs/releases/{stable_tag}.md")
    run(["git", "add", *stage_files])
    run(["git", "commit", "-m", f"release: promote {stable_tag} from {beta_tag}"])
    run(["git", "push", "origin", args.main_branch])
    # Create the tag with the release, so a tag-triggered build cannot race the signed APK.
    target = git_out(["rev-parse", "HEAD"])

    gh_exe = r"C:\Program Files\GitHub CLI\gh.exe"
    run([
        gh_exe, "release", "create", stable_tag,
        *[str(a) for a in assets], str(sums_path),
        "--title", f"Perch {stable_tag}",
        "--notes-file", str(stable_notes),
        "--latest", "--target", target,
    ])

    # 6. Sync main back to dev so next iteration stays aligned
    if sync_dev_after:
        run(["git", "checkout", args.dev_branch])
        res = run(["git", "merge", "--ff-only", args.main_branch], check=False)
        if res.returncode != 0:
            run(["git", "merge", "--no-edit", args.main_branch])
        if remote_origin:
            run(["git", "push", "origin", args.dev_branch])
        if plan["return_branch"] and plan["return_branch"] != args.dev_branch:
            run(["git", "checkout", plan["return_branch"]])

    print(f"[DONE] Promoted {stable_tag} as Latest Release on {args.main_branch}! Please run §5 online verification.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
