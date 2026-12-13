"""Locational Pro: tray icon + flyout window + local server, in one process.

A second start only shows the window of the copy that is already running.
`--show` opens the window at start (the installer's "Launch" uses it).
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import secrets
import socket
import sys
import threading
import time
import urllib.request
from logging.handlers import RotatingFileHandler

from lpro import paths
from lpro.paths import APP_NAME, DATA, LOGS

MUTEX = "Local\\IbnKabed.LocationalPro"
APP_ID = "IbnKabed.LocationalPro"
SESSION = DATA / "session.json"
PREFERRED_PORT = 47911


def _setup_logging() -> None:
    handler = RotatingFileHandler(LOGS / "locational-pro.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler],
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("pymobiledevice3", "asyncio", "uvicorn.access", "pywebview"):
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


def _show_running_copy() -> None:
    try:
        session = json.loads(SESSION.read_text(encoding="utf-8"))
        request = urllib.request.Request(f"http://127.0.0.1:{int(session['port'])}/api/window/show", data=b"{}",
                                         method="POST", headers={"x-lpro": str(session["secret"]),
                                                                 "Content-Type": "application/json"})
        ctypes.windll.user32.AllowSetForegroundWindow(-1)      # let the running copy take the foreground
        urllib.request.urlopen(request, timeout=5).close()
    except Exception:  # noqa: BLE001
        pass


def selftest() -> int:
    """Imports everything the app needs later (used to check a build): writes selftest.json."""
    result = {"ok": True, "version": paths.VERSION}
    try:
        import pystray._win32  # noqa: F401
        import uvicorn  # noqa: F401
        import webview  # noqa: F401
        from pymobiledevice3.lockdown import create_using_usbmux  # noqa: F401
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel  # noqa: F401
        from pymobiledevice3.services.amfi import AmfiService  # noqa: F401
        from pymobiledevice3.services.dvt.instruments.device_info import DeviceInfo  # noqa: F401
        from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider  # noqa: F401
        from pymobiledevice3.services.dvt.instruments.location_simulation import LocationSimulation  # noqa: F401
        from pymobiledevice3.services.dvt.instruments.process_control import ProcessControl  # noqa: F401
        from pymobiledevice3.services.mobile_image_mounter import auto_mount  # noqa: F401
        from pymobiledevice3.usbmux import list_devices  # noqa: F401

        from lpro import android, config, engine, flyout, license, server, tray  # noqa: F401
        assert android.confirms("last location=Location[gps 1.500000,2.500000 hAcc=5.0 et=+1s mock]", 1.5, 2.5)
        license.verify_token  # noqa: B018
        assert (paths.STATIC / "index.html").exists() and (paths.ASSETS / "tray-pin.png").exists()
        tray.pin_image("real")
        from lpro import phone_app
        import subprocess
        out = subprocess.run([str(phone_app.core_exe()), "version"], capture_output=True, timeout=30,
                             creationflags=phone_app.NO_WINDOW).stdout.decode()
        assert '"version"' in out, "the signing engine did not answer"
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

    from lpro.engine import LocationEngine
    from lpro.flyout import Flyout
    from lpro.license import License
    from lpro.server import build_app
    from lpro.tray import ICON_GUID, Tray

    port, secret = _free_port(), secrets.token_urlsafe(24)
    SESSION.write_text(json.dumps({"port": port, "secret": secret}), encoding="utf-8")
    holder: dict = {}

    engine = LocationEngine()
    license = License(DATA / "license.json")
    flyout = Flyout(f"http://127.0.0.1:{port}/", ICON_GUID)

    def run_in_loop(coro_factory):
        loop = holder.get("loop")
        if loop:
            asyncio.run_coroutine_threadsafe(coro_factory(), loop)

    def stop_all():
        flyout.quit()                 # ends the GUI loop; the rest follows in main()

    tray = Tray(on_open=flyout.toggle, on_reset=lambda: run_in_loop(engine.reset), on_stop=stop_all)
    for _ in range(3):
        if tray.start():
            break
        time.sleep(2)
    else:
        logging.error("tray icon failed three times; the app does not run without it")
        return 1
    engine.listeners.append(tray.update)

    app = build_app(engine, license, window=flyout, secret=secret,
                    on_ready=lambda loop: holder.__setitem__("loop", loop))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False))
    server_thread = threading.Thread(target=server.run, name="server", daemon=True)
    server_thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)

    if "--show" in argv:
        threading.Timer(1.0, flyout.show).start()
    try:
        flyout.run()                  # blocks until Quit
    finally:
        server.should_exit = True     # its shutdown returns the phone to its real location
        server_thread.join(30)
        tray.stop()
        try:
            SESSION.unlink()
        except OSError:
            pass
        kernel32.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
