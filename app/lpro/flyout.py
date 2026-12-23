"""The window: a borderless flyout above the tray icon.

It hides when it loses focus, on Escape and by a second click on the icon, has no taskbar or Alt+Tab entry,
and keeps its page while hidden. Built on pywebview (WebView2).
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
import uuid
from ctypes import wintypes

from .paths import APP_NAME, DATA

log = logging.getLogger("lpro.flyout")

WIDTH, HEIGHT = 400, 640      # logical pixels
MARGIN = 12                   # physical pixels between the window and the screen edge
REOPEN_GUARD_S = 0.4          # a click on the icon that just hid the window must not reopen it
GWL_EXSTYLE, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW = -20, 0x80, 0x40000
WATCH_MS, OPENING_LOOKS = 250, 4   # how often the active window is looked at, and how many looks belong to the opening
OFFSCREEN = -20000            # where the window waits, unseen, while its page loads


user32 = ctypes.WinDLL("user32")
user32.GetForegroundWindow.restype = user32.GetAncestor.restype = ctypes.c_ssize_t
user32.GetAncestor.argtypes = [ctypes.c_ssize_t, wintypes.UINT]
user32.SetForegroundWindow.argtypes = [ctypes.c_ssize_t]
user32.GetAsyncKeyState.restype = ctypes.c_short


def take_focus(hwnd: int) -> None:
    user32.SetForegroundWindow(hwnd)
    if user32.GetForegroundWindow() != hwnd:
        # Windows refused the foreground (the request did not come from a click on this
        # app). A tap on Alt lifts the refusal; without the foreground the flyout would
        # not notice a click outside it and would stay open.
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)


def pressed() -> bool:
    """A mouse button was pressed since the last call."""
    return bool((user32.GetAsyncKeyState(1) | user32.GetAsyncKeyState(2)) & 1)


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _NotifyIconIdentifier(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT), ("guidItem", _GUID)]


def tray_icon_rect(guid: str) -> tuple[int, int, int, int] | None:
    """Screen rectangle of the tray icon registered with `guid`, or None when it cannot be found."""
    try:
        raw = uuid.UUID(guid)
        ident = _NotifyIconIdentifier()
        ident.cbSize = ctypes.sizeof(ident)
        ident.guidItem = _GUID(raw.time_low, raw.time_mid, raw.time_hi_version, (ctypes.c_ubyte * 8)(*raw.bytes[8:]))
        rect = wintypes.RECT()
        if ctypes.windll.shell32.Shell_NotifyIconGetRect(ctypes.byref(ident), ctypes.byref(rect)) != 0:
            return None
        if rect.right <= rect.left or rect.bottom <= rect.top:
            return None
        return rect.left, rect.top, rect.right, rect.bottom
    except Exception:  # noqa: BLE001
        return None


def place(area: tuple[int, int, int, int], size: tuple[int, int], icon: tuple[int, int, int, int] | None,
          margin: int = MARGIN) -> tuple[int, int]:
    """Top-left corner for a window of `size` inside the working `area`: centred on the tray icon
    when it is known, otherwise in the bottom-right corner; always fully inside the area, on the
    edge of the area nearest the icon (the taskbar may be at any side)."""
    left, top, right, bottom = area
    width, height = size
    if icon is None:
        return max(left, right - width - margin), max(top, bottom - height - margin)
    cx, cy = (icon[0] + icon[2]) // 2, (icon[1] + icon[3]) // 2
    x = min(max(cx - width // 2, left + margin), right - width - margin)
    y = min(max(cy - height // 2, top + margin), bottom - height - margin)
    if cy >= bottom:
        y = bottom - height - margin          # taskbar at the bottom
    elif cy <= top:
        y = top + margin                      # at the top
    if cx >= right:
        x = right - width - margin            # at the right
    elif cx <= left:
        x = left + margin                     # at the left
    return max(left, x), max(top, y)


class Flyout:
    def __init__(self, url: str, tray_guid: str, on_quit=None) -> None:
        self.url = url
        self.tray_guid = tray_guid
        self.on_quit = on_quit
        self.window = None
        self.native = None
        self.visible = False
        self._hidden_at = 0.0
        self._watch = None
        self._owned, self._looks, self._outside, self._front = False, 0, 0, 0
        self._quitting = False
        self._ready = threading.Event()

    # ---------- life cycle (main thread) ----------
    def run(self) -> None:
        """Creates the window and blocks in the GUI loop until quit()."""
        import webview

        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        webview.settings["ALLOW_DOWNLOADS"] = False
        self.window = webview.create_window(
            APP_NAME, self.url, width=WIDTH, height=HEIGHT, frameless=True, easy_drag=False,
            x=OFFSCREEN, y=OFFSCREEN, on_top=True, resizable=False, shadow=True, text_select=True)
        self.window.events.closing += self._on_closing
        webview.start(self._after_start, storage_path=str(DATA / "webview"), private_mode=False)

    def _after_start(self) -> None:
        self.window.events.before_show.wait(30)
        self.native = self.window.native
        try:
            from System import Action

            def setup():
                # A tool window has no taskbar or Alt+Tab entry. The style is set on the live
                # window: WinForms' ShowInTaskbar would recreate it and abort WebView2's start.
                user32 = ctypes.windll.user32
                hwnd = self.native.Handle.ToInt64()
                user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
                user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
                user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
                style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
                from System.Windows.Forms import Timer
                self._watch = Timer()
                self._watch.Interval = WATCH_MS
                self._watch.Tick += self._look
            self.native.Invoke(Action(setup))
            # WebView2 cannot start inside a hidden window, so the window starts off-screen and
            # is hidden once its page is loaded.
            self.window.events.loaded.wait(30)
            if not self.visible:
                self.native.Invoke(Action(self.native.Hide))
        except Exception:  # noqa: BLE001
            log.exception("flyout setup")
        self._ready.set()

    def _on_closing(self):
        if self._quitting:
            return True
        self.hide()                # Alt+F4 hides; only Quit from the tray closes
        return False

    def _look(self, sender, args) -> None:
        """Hides the window when the user goes to another one. The Deactivate event is not used: it also comes for a
        moment while the window opens, which closed it as soon as it appeared, and never to a window Windows did not
        give the focus. The first second belongs to the opening: the focus is asked for again (a mouse press ends that
        second). After it, two looks in a row outside the window hide it."""
        if not self.visible or self._quitting:
            self._watch.Stop()
            return
        hwnd, front = self.native.Handle.ToInt64(), user32.GetForegroundWindow()
        if not front:
            return
        self._looks += 1
        if self._looks <= OPENING_LOOKS and pressed():
            self._looks = OPENING_LOOKS + 1
        if front == hwnd or user32.GetAncestor(front, 3) == hwnd:      # GA_ROOTOWNER: a dialog of its own
            if not self._owned:
                self._focus_page()
            self._owned, self._outside = True, 0
            return
        if self._looks <= OPENING_LOOKS:
            take_focus(hwnd)
            self._front = user32.GetForegroundWindow()
            return
        if not self._owned and front == self._front:
            return                 # Windows never gave it the focus: it waits until the user goes to another window
        self._outside += 1
        if self._outside < 2:
            return
        self._watch.Stop()
        self.visible = False
        self._hidden_at = time.monotonic()
        try:
            self.native.Hide()
        except Exception:  # noqa: BLE001
            log.exception("auto hide")

    def _focus_page(self) -> None:
        """The page takes the keyboard: without it a shown window ignores Escape until it is clicked."""
        try:
            self.native.browser.webview.Focus()
        except Exception:  # noqa: BLE001
            log.exception("page focus")

    # ---------- actions (any thread) ----------
    def _invoke(self, action) -> None:
        if not self._ready.wait(30) or self.native is None:
            return
        from System import Action
        try:
            self.native.Invoke(Action(action))
        except Exception:  # noqa: BLE001
            log.exception("flyout action")

    def show(self) -> None:
        def _show():
            from System.Drawing import Point
            from System.Windows.Forms import Screen

            area = Screen.PrimaryScreen.WorkingArea
            x, y = place((area.Left, area.Top, area.Right, area.Bottom),
                         (self.native.Width, self.native.Height), tray_icon_rect(self.tray_guid))
            self.native.Location = Point(x, y)
            self.visible = True
            self.native.Show()
            self.native.Activate()
            self._owned, self._looks, self._outside, self._front = False, 0, 0, 0
            pressed()                  # forgets the click that opened it
            take_focus(self.native.Handle.ToInt64())
            self._focus_page()
            self._watch.Start()
        self._invoke(_show)

    def hide(self) -> None:
        def _hide():
            self.visible = False
            self._hidden_at = time.monotonic()
            self._watch.Stop()
            self.native.Hide()
        self._invoke(_hide)

    def toggle(self) -> None:
        if self.visible:
            self.hide()
        elif time.monotonic() - self._hidden_at >= REOPEN_GUARD_S:
            self.show()

    def quit(self) -> None:
        self._quitting = True
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:  # noqa: BLE001
                log.exception("flyout quit")
