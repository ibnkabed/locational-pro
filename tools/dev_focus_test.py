"""Checks the flyout's manners on a running development copy: shows, hides when another window takes
the foreground, and has no taskbar entry (tool window style)."""
import ctypes
import sys
import time
from ctypes import wintypes

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from dev_shot import call  # noqa: E402

user32 = ctypes.windll.user32
user32.FindWindowW.restype = wintypes.HWND
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]


def window():
    """The biggest top-level window titled Locational Pro (the tray has a small hidden one too)."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        title = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, title, 64)
        if title.value == "Locational Pro":
            r = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            found.append(((r.right - r.left) * (r.bottom - r.top), hwnd))
        return True
    user32.EnumWindows(each, 0)
    return max(found)[1] if found else None


call("/api/window/show", {})
time.sleep(2)
hwnd = window()
rect = wintypes.RECT()
user32.GetWindowRect(hwnd, ctypes.byref(rect))
shown = bool(user32.IsWindowVisible(hwnd))
front = user32.GetForegroundWindow() == hwnd
tool = bool(user32.GetWindowLongPtrW(hwnd, -20) & 0x80)
# another window takes the foreground (the Alt tap lets this process hand the foreground over)
user32.keybd_event(0x12, 0, 0, 0)
user32.SetForegroundWindow(user32.GetShellWindow())
user32.keybd_event(0x12, 0, 2, 0)
time.sleep(1.5)
hidden = not user32.IsWindowVisible(hwnd)
print({"shown": shown, "foreground": front, "tool_window": tool, "rect": (rect.left, rect.top, rect.right, rect.bottom),
       "hides_on_focus_loss": hidden})
