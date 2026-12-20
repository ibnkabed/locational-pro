"""Locational Pro for Mac: sets the iPhone's or Android phone's location from the Mac.

The same core as Locational Pro for Windows (app/lpro: the engine, the license, the local server and the page), in a
normal Mac window. Closing the window only minimizes it to the Dock, so a set location keeps holding; Quit (Cmd+Q)
returns the phone to its real location and stops the app. A second start only shows the window of the copy that is
already running. `--selftest` checks the build without a phone.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.request
from logging.handlers import RotatingFileHandler
from pathlib import Path

if not getattr(sys, "frozen", False):          # from the source tree: the shared core in app/
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from lpro import paths  # noqa: E402
from lpro.paths import APP_NAME, DATA, LOGS  # noqa: E402

LOCK = DATA / "running.lock"
SESSION = DATA / "session.json"
PREFERRED_PORT = 47911
WIDTH, HEIGHT = 420, 680


def _setup_logging() -> None:
    handler = RotatingFileHandler(LOGS / "locational-pro.log", maxBytes=1_000_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(levelname)s %(name)s: %(message)s")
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
        urllib.request.urlopen(request, timeout=5).close()
    except Exception:  # noqa: BLE001
        pass


class MacWindow:
    """The page in a normal Mac window; the server calls show() and hide() like the Windows flyout's."""

    def __init__(self, url: str):
        self.url, self.window, self.quitting = url, None, False

    def show(self) -> None:
        if self.window:
            self.window.restore()
            self.window.show()

    def hide(self) -> None:
        if self.window:
            self.window.minimize()

    def toggle(self) -> None:
        self.show()

    def quit(self) -> None:
        self.quitting = True
        if self.window:
            self.window.destroy()

    def _closing(self):
        if self.quitting:
            return True
        threading.Thread(target=self.hide, daemon=True).start()
        return False                                   # keep holding the location: minimize instead

    def run(self) -> None:
        import webview

        self.window = webview.create_window(APP_NAME, self.url, width=WIDTH, height=HEIGHT, resizable=False,
                                            background_color="#F5F6F8")
        self.window.events.closing += self._closing
        webview.start(private_mode=False, storage_path=str(DATA / "webview"))


def selftest() -> int:
    """Imports everything the app needs later (used to check a build): writes selftest.json."""
    result = {"ok": True, "version": paths.VERSION, "platform": sys.platform}
    try:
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

        from lpro import android, config, engine, license, server  # noqa: F401
        assert android.confirms("last location=Location[gps 1.500000,2.500000 hAcc=5.0 et=+1s mock]", 1.5, 2.5)
        assert android.TOOLS_URL.endswith("darwin.zip") and android.TOOL_FILES == ("adb",)
        assert len(license.machine_id()) == 64
        assert isinstance(engine.LocationEngine().apple, engine.NoServiceWatch)
        assert (paths.STATIC / "index.html").exists(), "the page is missing"
    except Exception as error:  # noqa: BLE001
        result = {"ok": False, "error": f"{error.__class__.__name__}: {error}"}
    (DATA / "selftest.json").write_text(json.dumps(result), encoding="utf-8")
    print(json.dumps(result))
    return 0 if result["ok"] else 1


def main(argv: list[str]) -> int:
    paths.ensure()
    if "--selftest" in argv:
        return selftest()
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _show_running_copy()
        return 0
    _setup_logging()

    import uvicorn

    from lpro.engine import LocationEngine
    from lpro.license import License
    from lpro.server import build_app

    port, secret = _free_port(), secrets.token_urlsafe(24)
    SESSION.write_text(json.dumps({"port": port, "secret": secret}), encoding="utf-8")
    os.chmod(SESSION, 0o600)
    holder: dict = {}

    engine = LocationEngine()
    license = License(DATA / "license.json")
    window = MacWindow(f"http://127.0.0.1:{port}/")

    app = build_app(engine, license, window=window, secret=secret,
                    on_ready=lambda loop: holder.__setitem__("loop", loop))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None, access_log=False))
    server_thread = threading.Thread(target=server.run, name="server", daemon=True)
    server_thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    try:
        window.run()                  # blocks until Quit
    finally:
        server.should_exit = True     # its shutdown returns the phone to its real location
        server_thread.join(30)
        try:
            SESSION.unlink()
        except OSError:
            pass
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
