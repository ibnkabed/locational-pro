"""Tray icon: Downloadal's master switch.

The mark is white; a red dot means an app needs the user (a renewal failed or Apple wants a new sign-in).
Left click toggles the window. Menu: open, renew now, then Quit last (asks first).
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
import uuid

from PIL import Image, ImageDraw

from .paths import APP_NAME, ASSETS

log = logging.getLogger("dl.tray")

TRAY_SIZE = 48
# Downloadal's own tray identity; never reuse elsewhere. Development runs pass a throwaway one.
ICON_GUID = os.environ.get("DOWNLOADAL_TRAY_GUID") or "c3f1a6e2-7b84-4d59-9e0a-61d2f8b4a7c5"
NIF_GUID = 0x20
NIM_ADD, NIM_DELETE = 0, 2
MARK = ASSETS / "tray-mark.png"


def tray_image(attention: bool = False, size: int = TRAY_SIZE) -> Image.Image:
    """The white mark, with a red dot in its corner when an app needs the user."""
    try:
        img = Image.open(MARK).convert("RGBA").resize((size, size), Image.LANCZOS)
    except OSError:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        ImageDraw.Draw(img).rounded_rectangle((4, 4, size - 4, size - 4), 10, outline=(255, 255, 255, 255), width=4)
    if attention:
        d = size // 3
        ImageDraw.Draw(img).ellipse((size - d - 1, 1, size - 1, d + 1), fill=(255, 59, 48, 255))
    return img


def confirm_close() -> bool:
    try:
        return ctypes.windll.user32.MessageBoxW(
            None, f"Quit {APP_NAME}?\nApps are not renewed while it is closed.", APP_NAME, 0x50024) == 6
    except Exception:  # noqa: BLE001
        return False


def _icon_class(pystray):
    """pystray Icon registered with Downloadal's own GUID, so it never sticks to another app's icon."""
    base = pystray.Icon
    if not hasattr(base, "_message"):
        return base
    raw = uuid.UUID(ICON_GUID)

    class Icon(base):
        def _message(self, code, flags, **kwargs):
            from pystray._util import win32

            value = win32.NOTIFYICONDATAW.GUID(raw.time_low, raw.time_mid, raw.time_hi_version,
                                               (ctypes.c_ubyte * 8)(*raw.bytes[8:]))

            def send(message, message_flags, **extra):
                if getattr(self, "_no_guid", False):
                    identity = {"uID": 0}
                else:
                    identity = {"uFlags": message_flags | NIF_GUID, "guidItem": value}
                return win32.Shell_NotifyIcon(message, win32.NOTIFYICONDATAW(
                    cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW), hWnd=self._hwnd,
                    **{"uFlags": message_flags, **identity}, **extra))

            if code == NIM_ADD and not getattr(self, "_no_guid", False):
                send(NIM_DELETE, 0)
            if not send(code, flags, **kwargs) and code == NIM_ADD and not getattr(self, "_no_guid", False):
                self._no_guid = True
                send(code, flags, **kwargs)

    return Icon


class Tray:
    def __init__(self, on_open, on_renew, on_stop, confirm=confirm_close) -> None:
        self.on_open, self.on_renew, self.on_stop, self.confirm = on_open, on_renew, on_stop, confirm
        self.icon = None
        self.attention = False
        self._asking = False

    def entries(self):
        return [
            (f"Open {APP_NAME}", self.on_open),
            ("Renew apps now", self.on_renew),
            (None, None),
            (f"Quit {APP_NAME}", self.stop_clicked),
        ]

    def stop_clicked(self) -> None:
        if self._asking:
            return
        self._asking = True
        threading.Thread(target=self.confirm_then_stop, name="tray-confirm", daemon=True).start()

    def confirm_then_stop(self) -> bool:
        try:
            if not self.confirm():
                return False
            self.on_stop()
            return True
        finally:
            self._asking = False

    def start(self) -> bool:
        import pystray

        items = []
        for i, (label, handler) in enumerate(self.entries()):
            if label is None:
                items.append(pystray.Menu.SEPARATOR)
            else:
                items.append(pystray.MenuItem(label, (lambda h: lambda icon, item: h())(handler), default=(i == 0)))
        try:
            self.icon = _icon_class(pystray)("downloadal", tray_image(), APP_NAME, pystray.Menu(*items))
        except Exception as error:  # noqa: BLE001
            log.warning("tray create failed: %s", error)
            return False
        ready = threading.Event()
        threading.Thread(target=self.icon.run, kwargs={"setup": lambda icon: (setattr(icon, "visible", True), ready.set())},
                         name="tray", daemon=True).start()
        return ready.wait(10)

    def update(self, manager) -> None:
        attention = manager.attention()
        if attention == self.attention or self.icon is None:
            return
        self.attention = attention
        try:
            self.icon.icon = tray_image(attention)
            self.icon.title = f"{APP_NAME} — an app needs you" if attention else APP_NAME
        except Exception as error:  # noqa: BLE001
            log.warning("tray paint failed: %s", error)

    def stop(self) -> None:
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:  # noqa: BLE001
                pass
