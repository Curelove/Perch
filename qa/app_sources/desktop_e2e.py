"""Windows-only smoke test against the actual host on a secondary display.

Run after dotnet build desktop/PerchHost.csproj -c Release. Requires pywin32
and Playwright (CDP client only). Never use a daily profile or the OS cursor.
"""
import ctypes
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import win32api
import win32con
import win32gui
import win32process
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from perch import app_sources, app_update, db

USER = ctypes.windll.user32


def wait(check, label, seconds=10):
    stop = time.monotonic() + seconds
    while time.monotonic() < stop:
        result = check()
        if result:
            return result
        time.sleep(0.08)
    raise AssertionError(f"Timed out waiting for {label}")


def secondary():
    USER.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
    if not USER.SetThreadDpiAwarenessContext(-4):
        raise RuntimeError("Per-monitor DPI mode unavailable")
    for handle, _, _ in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        if not info["Flags"] & 1:
            x, y, r, b = info["Work"]
            if r - x >= 1200 and b - y >= 800:
                return x, y, r, b
    raise RuntimeError("A secondary display is required for this test")


def windows(pid):
    result = []

    def collect(hwnd, _):
        if win32process.GetWindowThreadProcessId(hwnd)[1] == pid and win32gui.IsWindowVisible(hwnd):
            if win32gui.GetClassName(hwnd).startswith("WindowsForms10."):
                result.append(hwnd)
        return True

    win32gui.EnumWindows(collect, None)
    return result


def point(hwnd, x, y):
    scale = USER.GetDpiForWindow(hwnd) / 96
    return win32api.MAKELONG(round(x * scale), round(y * scale))


def click(hwnd):
    # WM_* messages to the specific HWND only. No real input or foreground activation.
    _, _, w, h = win32gui.GetClientRect(hwnd)
    pos = win32api.MAKELONG(round(w * 0.30), h - round(25 * USER.GetDpiForWindow(hwnd) / 96))
    for msg, flags in [(win32con.WM_LBUTTONDOWN, 1), (win32con.WM_LBUTTONUP, 0)]:
        win32gui.PostMessage(hwnd, msg, flags, pos)
    wait(lambda: not win32gui.IsWindow(hwnd), "card click", 3)


def run(directory, area):
    profile = directory / "profile"
    os.environ.update(PERCH_DATA_DIR=str(profile), PERCH_SECRET_DIR=str(profile / "secrets"))
    db.init_db()
    db.update_settings({"close_to_tray": False, "desktop_dnd": False, "desktop_sound": False,
                        "desktop_card_duration_sec": 4, "scheduler_paused": True})
    app_update.handle({"action": "off"})
    task = app_sources.create_source("隔离任务", "tasks")
    tid = task["source"]["id"]
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def send(kind="task_done"):
        data = {"events": [{"id": secrets.token_hex(8), "type": kind, "ts": int(time.time())}]}
        req = urllib.request.Request(f"{base}/api/apps/{tid}/events", data=json.dumps(data).encode(),
                                     headers={"Authorization": "Bearer " + task["key"], "Content-Type": "application/json"})
        with op.open(req, timeout=3) as response:
            assert len(json.load(response)["accepted"]) == 1

    build = ROOT / "desktop" / "bin" / "Release" / "net9.0-windows" / "win-x64"
    app = directory / "host"
    shutil.copytree(build, app)
    (app / "assets").mkdir(exist_ok=True)
    shutil.copyfile(ROOT / "assets" / "perch.ico", app / "assets" / "perch.ico")
    for folder in ("ui", "perch"):
        shutil.copytree(ROOT / folder, app / folder, ignore=shutil.ignore_patterns("__pycache__"))
    (app / "perch_host.json").write_text(json.dumps({"preferredPort": port, "title": "Perch isolated QA"}))
    env = dict(os.environ, PERCH_PYTHON=sys.executable, PYTHONDONTWRITEBYTECODE="1",
               WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--remote-debugging-port=0 --disable-background-networking",
               WEBVIEW2_USER_DATA_FOLDER=str(profile / "WebView2"))
    x, y, right, bottom = area
    bounds = f"{x+20},{y+20},{min(1440,right-x-50)},{min(960,bottom-y-50)}"
    proc = subprocess.Popen([str(app / "Perch.exe"), "--bounds", bounds, "--no-activate"], cwd=app, env=env)
    main = None
    try:
        main = wait(lambda: next((w for w in windows(proc.pid) if win32gui.GetWindowText(w) == "Perch isolated QA"), None),
                    "isolated host")
        def cards():
            return [w for w in windows(proc.pid) if w != main and not win32gui.GetWindowText(w)]

        def on_screen(w):
            l, t, r, b = win32gui.GetWindowRect(w)
            assert x <= l < r <= right and y <= t < b <= bottom, (area, (l, t, r, b))
            assert win32gui.GetForegroundWindow() not in (main, w)
            if w != main:
                dpi = USER.GetDpiForWindow(w)
                assert dpi == USER.GetDpiForWindow(main)
                assert (r - l, b - t) == (round(392 * dpi / 96), round(142 * dpi / 96))
            print("secondary display", (l, t, r, b), "dpi", USER.GetDpiForWindow(w), flush=True)

        on_screen(main)
        cdp = wait(lambda: next(profile.rglob("DevToolsActivePort"), None), "isolated WebView2", 25)
        dev_port = int(cdp.read_text().splitlines()[0])
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{dev_port}", timeout=10000)
            page = browser.contexts[0].pages[0]
            page.set_default_timeout(6500)
            page.wait_for_url(base + "/", timeout=15000)
            page.wait_for_function("window.__perch?.S.loaded")
            assert page.evaluate("window.__perch.S.appSourcesAvailable")
            assert page.evaluate("window.__perch.S.appSources.length") == 1
            request = urllib.request.Request(base + "/api/bootstrap", headers={"Sec-Fetch-Site": "same-origin"})
            with op.open(request, timeout=3) as response:
                assert not json.load(response)["app_sources"]
            page.evaluate("window.__qaDocument = true")
            errors = []
            page.on("pageerror", lambda error: errors.append(error.name))
            print("PASS desktop bootstrap", flush=True)
            page.click('[data-drawer="settings"]')
            page.click('#drawer [data-app-action="open-add"]')
            page.fill('#app-add-name', '隔离规则')
            page.click('#app-add-form [type="submit"]')
            page.wait_for_selector('#app-agent-text')
            # Only compare the in-memory values inside the isolated document.
            page.evaluate("window.__qaGuide = document.querySelector('#app-agent-text').value; void 0")
            send()
            card = wait(cards, "app card")[0]
            time.sleep(0.4)
            on_screen(card)
            win32gui.PostMessage(card, win32con.WM_MOUSEMOVE, 0, point(card, 110, 55))
            time.sleep(0.3)
            # Without moving the physical pointer Windows cancels tracking immediately.
            # Send WinForms' actual entry notification directly to the real card.
            enter = win32gui.RegisterWindowMessage("WinFormsMouseEnter")
            win32gui.PostMessage(card, enter, 0, 0)
            time.sleep(5.3)
            assert win32gui.IsWindow(card), "hover did not pause expiry"
            print("PASS real card and hover beyond 4s", flush=True)
            click(card)
            page.wait_for_selector("#toasts .toast:has-text('已保留')")
            assert page.evaluate("window.__qaDocument && !!window.__qaGuide && document.querySelector('#app-agent-text').value === window.__qaGuide")
            page.evaluate("delete window.__qaGuide")
            page.click("#app-modal-close-btn")
            page.wait_for_selector('.app-head-title:has-text("隔离任务")')
            print("PASS deferred focus after one-time guide", flush=True)
            page.click('.app-src-item:has-text("隔离规则")')
            page.click('[data-app-action="toggle-rules"]')
            field = '[data-app-rule-min="detail"][data-event="sponsor"]'
            page.fill(field, "17.25")
            send()
            click(wait(cards, "draft card")[0])
            page.wait_for_timeout(500)
            assert page.input_value(field) == "17.25"
            page.click('[data-app-action="save-rules"]')
            page.wait_for_selector('.app-head-title:has-text("隔离任务")')
            assert page.evaluate("window.__qaDocument && window.__perch.S.appSources.some(s => s.rules.sponsor?.min_value === 17.25)")
            print("PASS deferred focus after draft and save", flush=True)
            db.update_settings({"desktop_dnd": True})
            send()
            for _ in range(65):
                assert not cards(), "DND card escaped"
                time.sleep(0.1)
            assert app_sources.list_records(tid)[1]["records"][0]["delivery"] == "muted"
            send("test")
            card = wait(cards, "explicit test while muted")[0]
            win32gui.PostMessage(card, enter, 0, 0)
            time.sleep(1)
            win32gui.PostMessage(card, 0x02A3, 0, 0)  # WM_MOUSELEAVE
            wait(lambda: not win32gui.IsWindow(card), "expiry after hover", 8)
            print("PASS DND, test exception and expiry", flush=True)
            db.update_settings({"desktop_dnd": False})
            page.click('[data-tab="video"]')
            send()
            click(wait(cards, "warm focus")[0])
            page.wait_for_selector('.app-head-title:has-text("隔离任务")')
            assert page.evaluate("window.__qaDocument && window.__perch.S.activeTab === 'apps'")
            on_screen(main)
            print("PASS immediate warm focus without reload", flush=True)
            # Use the built-in desktop channel test. No Bilibili account, request
            # or external notifier is needed to occupy the non-app slots.
            db.update_settings({"desktop_card_duration_sec": 15})
            for _ in range(3):
                assert page.evaluate("() => window.__perch.api('/api/notifiers/desktop_toast/test', {method:'POST'}).then(r=>r.ok)")
            legacy = set(wait(lambda: cards() if len(cards()) == 3 else None, "legacy stack"))
            for _ in range(6):
                send()
            time.sleep(3.5)
            assert legacy == set(cards()), "app burst displaced another channel"
            assert len(app_sources.list_records(tid)[1]["records"]) == 11
            print("PASS three legacy slots protected through app burst", flush=True)
            assert not errors, errors
    finally:
        if main and win32gui.IsWindow(main):
            win32gui.PostMessage(main, win32con.WM_CLOSE, 0, 0)
        try:
            proc.wait(6)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(5)
        wait(lambda: not windows(proc.pid), "isolated host shutdown")
        with socket.socket() as probe:
            probe.settimeout(1)
            assert probe.connect_ex(("127.0.0.1", port)) != 0, "backend remained after host exit"
        time.sleep(1)


if __name__ == "__main__":
    display = secondary()
    (ROOT / "data").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "data", prefix="qa-host-") as td:
        run(Path(td), display)
