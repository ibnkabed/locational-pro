"""Downloadal: installs IbnKabed's iPhone apps from Windows with a free Apple Account, and renews them.

Tray icon + flyout window + local server, in one process. A second start only shows the window of the copy
already running. `--show` opens the window at start; `--background` starts hidden (used at sign-in to Windows).
"""
from __future__ import annotations

import ctypes
import json
import logging
import secrets
import socket
import sys
import threading
import time
import urllib.request
import winreg
from logging.handlers import RotatingFileHandler

from dl import paths
from dl.paths import APP_ID, APP_NAME, DATA, LOGS

MUTEX = "Local\\IbnKabed.Downloadal"
SESSION = DATA / "session.json"
PREFERRED_PORT = 47931
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _setup_logging() -> None:
    handler = RotatingFileHandler(LOGS / "downloadal.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("asyncio", "uvicorn.access", "pywebview"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _free_port() -> int:
    for port in (PREFERRED_PORT, 0):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free local port")


def set_autostart(on: bool) -> None:
    """Starts Downloadal hidden at sign-in to Windows, so apps are renewed without opening it."""
    if not getattr(sys, "frozen", False):
        return
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if on:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{sys.executable}" --background')
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except OSError as error:
        logging.warning("autostart: %s", error)


def _show_running_copy() -> None:
    try:
        session = json.loads(SESSION.read_text(encoding="utf-8"))
        request = urllib.request.Request(f"http://127.0.0.1:{int(session['port'])}/api/window/show", data=b"{}",
                                         method="POST", headers={"x-dl": str(session["secret"]),
                                                                 "Content-Type": "application/json"})
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
        urllib.request.urlopen(request, timeout=5).close()
    except Exception:  # noqa: BLE001
        pass


def selftest() -> int:
    """Imports everything the app needs and asks the engine its version (used to check a build)."""
    result = {"ok": True, "version": paths.VERSION}
    try:
        import pystray._win32  # noqa: F401
        import uvicorn  # noqa: F401
        import webview  # noqa: F401

        from dl import catalog, core, flyout, manager, server, tray  # noqa: F401
        assert (paths.STATIC / "index.html").exists()
        version = core.run_simple(["version"])
        assert version.get("event") == "version", version
        result["core"] = version.get("version")
        tray.tray_image(True)
    except Exception as error:  # noqa: BLE001
        result = {"ok": False, "error": f"{error.__class__.__name__}: {error}"}
    (DATA / "selftest.json").write_text(json.dumps(result), encoding="utf-8")
    return 0 if result["ok"] else 1


def main(argv: list[str]) -> int:
    paths.ensure()
    if "--selftest" in argv:
        return selftest()
    kernel32 = ctypes.windll.kernel32
    mutex = kernel32.CreateMutexW(None, False, MUTEX)
    if kernel32.GetLastError() == 183:          # ERROR_ALREADY_EXISTS
        _show_running_copy()
        return 0
    _setup_logging()
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:  # noqa: BLE001
        pass

    import uvicorn

    from dl.flyout import Flyout
    from dl.manager import Manager
    from dl.server import build_app
    from dl.tray import ICON_GUID, Tray

    port, secret = _free_port(), secrets.token_urlsafe(24)
    SESSION.write_text(json.dumps({"port": port, "secret": secret}), encoding="utf-8")
    manager = Manager()
    set_autostart(bool(manager.settings.get("autostart", True)))
    flyout = Flyout(f"http://127.0.0.1:{port}/", ICON_GUID)

    def stop_all():
        flyout.quit()

    tray = Tray(on_open=flyout.toggle, on_renew=lambda: threading.Thread(target=manager.renew_now, daemon=True).start(),
                on_stop=stop_all)
    for _ in range(3):
        if tray.start():
            break
        time.sleep(2)
    else:
        logging.error("tray icon failed three times; the app does not run without it")
        return 1
    manager.listeners.append(tray.update)
    tray.update(manager)
    threading.Thread(target=manager.run_renewals, name="renewals", daemon=True).start()

    app = build_app(manager, window=flyout, secret=secret, autostart=set_autostart)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False))
    server_thread = threading.Thread(target=server.run, name="server", daemon=True)
    server_thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)

    if "--show" in argv or "--background" not in argv:
        threading.Timer(1.0, flyout.show).start()
    try:
        flyout.run()
    finally:
        manager.stop()
        server.should_exit = True
        server_thread.join(10)
        tray.stop()
        try:
            SESSION.unlink()
        except OSError:
            pass
        kernel32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
