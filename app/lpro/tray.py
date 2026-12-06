"""Tray icon: the app's master switch.

Colours: white = phone linked at its real location; blue = location changed; red = no phone;
green for LINKED_MS when the phone links (or is already there at start), then white.
Left click toggles the window. Menu: open, restore the real location, then Quit last (asks first).
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
import uuid

from PIL import Image

from .paths import APP_NAME, ASSETS

log = logging.getLogger("lpro.tray")

TRAY_SIZE = 48
# Locational Pro's own tray identity; never reuse elsewhere. Runs from python.exe during
# development pass a throwaway one in LPRO_TRAY_GUID, so Windows does not bind the real one
# to the wrong program path.
ICON_GUID = os.environ.get("LPRO_TRAY_GUID") or "5d0e7c2a-91b4-4e3f-8a6d-2f7b9c41e8a3"
NIF_GUID = 0x20
NIM_ADD, NIM_DELETE = 0, 2
LINKED_MS = 2500
COLORS = {"real": (255, 255, 255, 255), "fake": (10, 132, 255, 255), "nophone": (255, 59, 48, 255),
          "linked": (52, 199, 89, 255)}
COLORS["start"] = COLORS["real"]
TIPS = {"real": f"{APP_NAME} — iPhone linked, real location", "fake": f"{APP_NAME} — location changed",
        "nophone": f"{APP_NAME} — no iPhone linked", "linked": f"{APP_NAME} — iPhone linked",
        "start": APP_NAME}
PIN_MASK = ASSETS / "tray-pin.png"


def pin_image(color: str = "real", size: int = TRAY_SIZE) -> Image.Image:
    """The app's pin, 47 px high in a `size` square, tinted with the state's colour."""
    mask = Image.open(PIN_MASK).getchannel("A")
    height = size - 1
    width = max(1, round(mask.width * height / mask.height))
    mask = mask.resize((width, height), Image.LANCZOS)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img.paste(Image.new("RGBA", mask.size, COLORS[color]), ((size - width) // 2, (size - height) // 2), mask)
    return img


def confirm_close() -> bool:
    """Yes/No box, question icon, foreground and topmost. True on Yes."""
    try:
        return ctypes.windll.user32.MessageBoxW(
            None, f"Quit {APP_NAME}?\nThe iPhone returns to its real location.", APP_NAME, 0x50024) == 6
    except Exception:  # noqa: BLE001
        return False


def _icon_class(pystray):
    """pystray Icon registered with the app's own GUID, so it never sticks to another app's icon."""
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
    def __init__(self, on_open, on_reset, on_stop, confirm=confirm_close) -> None:
        self.on_open = on_open        # thread-safe callables
        self.on_reset = on_reset
        self.on_stop = on_stop
        self.confirm = confirm
        self.icon = None
        self.look = "start"
        self._timer: threading.Timer | None = None
        self._asking = False

    # The menu as plain (label, handler) pairs, so its order is testable without a tray.
    def entries(self):
        return [
            (f"Open {APP_NAME}", self.on_open),
            ("Restore real location", self.on_reset),
            (None, None),
            (f"Quit {APP_NAME}", self.stop_clicked),
        ]

    def stop_clicked(self) -> None:
        # The yes/no box runs on its own thread: opened inside the menu handler its buttons
        # ignore clicks. One box at a time.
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
            self.icon = _icon_class(pystray)("locational-pro", pin_image("start"), TIPS["start"], pystray.Menu(*items))
        except Exception as error:  # noqa: BLE001
            log.warning("tray create failed: %s", error)
            return False
        ready = threading.Event()
        threading.Thread(target=self.icon.run, kwargs={"setup": lambda icon: (setattr(icon, "visible", True), ready.set())},
                         name="tray", daemon=True).start()
        return ready.wait(10)

    # ---- state -> look ----
    def next_look(self, simulated: bool, seen: bool) -> str:
        """Blue while simulated, red with no phone, green when the phone links (also when it is
        already there at start), white otherwise; the return from blue is white."""
        if simulated:
            return "fake"
        if not seen:
            return "nophone"
        return "linked" if self.look in ("start", "nophone", "linked") else "real"

    def update(self, state: dict) -> None:
        seen = bool(state.get("device")) and not state.get("why")
        look = self.next_look(bool(state.get("simulated")), seen)
        if look == self.look:
            return
        self._set(look)
        if look == "linked":
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(LINKED_MS / 1000, lambda: self.look == "linked" and self._set("real"))
            self._timer.daemon = True
            self._timer.start()

    def _set(self, look: str) -> None:
        self.look = look
        if self.icon is not None:
            try:
                self.icon.icon = pin_image(look)
                self.icon.title = TIPS[look]
            except Exception as error:  # noqa: BLE001
                log.warning("tray paint failed: %s", error)

    def stop(self) -> None:
        if self._timer:
            self._timer.cancel()
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:  # noqa: BLE001
                pass
