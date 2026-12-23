"""Drives the real window on a Windows machine of the cloud build and checks how it opens and closes:
it stays when another program takes the focus while it opens, hides on Escape, and hides on a click outside it.

    python tools/flyout_check.py "<window title>" <out folder> -- <the command that starts the app>

It takes the keyboard, the mouse and the focus, so it runs only where CI is set. The command is run again to show the window.
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32")
user32.SetProcessDPIAware()
user32.GetForegroundWindow.restype = ctypes.c_ssize_t
user32.SetForegroundWindow.argtypes = [ctypes.c_ssize_t]
user32.IsWindowVisible.argtypes = [ctypes.c_ssize_t]
user32.GetWindowRect.argtypes = [ctypes.c_ssize_t, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowTextW.argtypes = [ctypes.c_ssize_t, wintypes.LPWSTR, ctypes.c_int]
OTHER = "Another program"
OTHER_CODE = ("import tkinter as t; r=t.Tk(); r.title(%r); r.geometry('200x160+0+0'); "
              "t.Entry(r).pack(); r.mainloop()" % OTHER)


def windows(title: str) -> list[int]:
    """Visible, on-screen top-level windows with this title, the biggest first."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_ssize_t, ctypes.c_ssize_t)
    def each(hwnd, _):
        text = ctypes.create_unicode_buffer(128)
        user32.GetWindowTextW(hwnd, text, 128)
        if text.value == title and user32.IsWindowVisible(hwnd):
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            size = (r.right - r.left) * (r.bottom - r.top)
            if r.left > -5000 and size > 20000:
                found.append((size, hwnd))
        return True
    user32.EnumWindows(each, 0)
    return [h for _, h in sorted(found, reverse=True)]


def until(test, seconds: float):
    """Seconds until test() holds, or None."""
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        if test():
            return round(time.monotonic() - start, 2)
        time.sleep(0.02)
    return None


def key(code: int) -> None:
    user32.keybd_event(code, 0, 0, 0)
    time.sleep(0.03)
    user32.keybd_event(code, 0, 2, 0)


def click(x: int, y: int) -> None:
    user32.SetCursorPos(x, y)
    time.sleep(0.05)
    user32.mouse_event(2, 0, 0, 0, 0)
    time.sleep(0.03)
    user32.mouse_event(4, 0, 0, 0, 0)


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD)] + [
        (n, ctypes.c_ssize_t) for n in ("active", "focus", "capture", "menu", "move", "caret")] + [("rect", wintypes.RECT)]


def keyboard() -> str:
    """The class of the control that has the keyboard, or why none has it."""
    info = GuiThreadInfo()
    info.cbSize = ctypes.sizeof(info)
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)):
        return "unknown"
    name = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(ctypes.c_ssize_t(info.focus), name, 128)
    return f"{name.value or 'no control'} (flags {info.flags})"


def shot(folder: Path, name: str) -> None:
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(folder / f"{name}.png")
    except Exception as error:  # noqa: BLE001
        print("no picture:", error)


def main() -> int:
    if not os.environ.get("CI"):
        raise SystemExit("This check takes the mouse and the keyboard: it runs only on the cloud build.")
    title, out, command = sys.argv[1], Path(sys.argv[2]), sys.argv[sys.argv.index("--") + 1:]
    out.mkdir(parents=True, exist_ok=True)
    result, bad = {}, []

    def check(name: str, value, good: bool) -> None:
        result[name] = value
        print(("ok   " if good else "FAIL ") + name, value, flush=True)
        if not good:
            bad.append(name)

    user32.SystemParametersInfoW(0x2001, 0, None, 0)      # SPI_SETFOREGROUNDLOCKTIMEOUT: any program may take the focus
    other = subprocess.Popen([sys.executable, "-c", OTHER_CODE])
    until(lambda: windows(OTHER), 20)
    thief = windows(OTHER)[0]
    subprocess.Popen(command)
    shown = lambda: bool(windows(title))  # noqa: E731

    took = until(shown, 90)
    check("opens", took, took is not None)
    if took is None:
        shot(out, "never-opened")
        other.kill()
        return 1
    # Another program takes the focus for a moment while the window opens.
    time.sleep(0.1)
    user32.SetForegroundWindow(thief)
    result["focus was taken"] = user32.GetForegroundWindow() == thief
    time.sleep(3)
    check("stays open when the focus is taken while it opens", shown(), shown())
    shot(out, "1-open")
    hwnd = (windows(title) or [0])[0]
    if hwnd:
        check("has the focus again", user32.GetForegroundWindow() == hwnd, user32.GetForegroundWindow() == hwnd)

    def show_again(why: str) -> None:
        if not shown():
            subprocess.Popen(command)
            until(shown, 30)
            time.sleep(3)
        check(f"open before {why}", shown(), shown())

    for turn in ("first", "second"):
        show_again(f"Escape, {turn} opening")
        result[f"keyboard, {turn} opening"] = keyboard()
        print("     the keyboard is in", keyboard(), flush=True)
        key(0x1B)
        took = until(lambda: not shown(), 3)
        check(f"Escape hides it, {turn} opening", took, took is not None)
        if took is None:
            shot(out, f"2-escape-{turn}")
            break
        time.sleep(1)
    show_again("the click")
    click(100, 120)
    took = until(lambda: not shown(), 3)
    check("a click outside hides it", took, took is not None)
    shot(out, "3-end")
    (out / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    other.kill()
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
