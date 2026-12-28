"""Standalone Windows worker. Run with the private copy of the installed Python."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time

PRODUCT = ("assets", "ui", "perch", "runtime", "LICENSE", "README.md", "SECURITY.md", "Perch.exe")


def wait_for_host(pid):
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x00100000, False, pid)
    if not handle:
        if ctypes.get_last_error() == 87:
            return
        raise OSError("无法等待主程序关闭")
    h = ctypes.c_void_p(handle)
    try:
        if k32.WaitForSingleObject(h, 60000) != 0:
            raise OSError("Perch 仍在使用")
    finally:
        k32.CloseHandle(h)


def move_item(src, dest):
    for n in range(30):
        try:
            os.replace(src, dest)
            return
        except PermissionError:
            if n == 29:
                raise
            time.sleep(.2)


def apply(root, work, start):
    if (root / ".git").exists() or work.parent != root:
        raise ValueError("不允许覆盖此目录")
    backup = work / "previous"
    backup.mkdir()
    undo = []
    try:
        for name in PRODUCT:
            current = root / name
            incoming = work / "Perch" / name
            if not incoming.exists() or incoming.resolve() != incoming or current.resolve() != current:
                raise ValueError("应用目录异常")
            if current.exists():
                move_item(current, backup / name)
                undo.append((backup / name, current))
            move_item(incoming, current)
            undo.append((current, incoming))
        start(root)
    except Exception:
        for a, b in reversed(undo):
            move_item(a, b)
        raise


def launch(root):
    proc = subprocess.Popen([str(root / "Perch.exe")], cwd=root)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        return
    raise RuntimeError("新版本未能启动")


if __name__ == "__main__":
    stage = Path(__file__).resolve().parent
    home = stage.parent
    try:
        wait_for_host(int(sys.argv[1]))
        try:
            apply(home, stage, launch)
        except Exception:
            if not any((stage / "previous" / n).exists() for n in PRODUCT):
                subprocess.Popen([str(home / "Perch.exe")], cwd=home)
            raise
    except Exception:
        ctypes.windll.user32.MessageBoxW(None, "未完成更新，请检查文件权限和占用情况。\n备份位置为 " + str(stage / "previous"), "Perch", 0x30)
        sys.exit(1)
