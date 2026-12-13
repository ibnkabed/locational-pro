"""What Downloadal does: installs apps, remembers them, and renews them before Apple's 7 days end.

An app installed with a free Apple Account stops opening 7 days after it was signed. Downloadal renews each
app it installed once it has less than RENEW_BEFORE left, whenever the iPhone can be reached (by cable, or on
the same Wi-Fi once Wi-Fi sync was switched on at the first install). Renewing uses the password kept in
Windows Credential Manager ("remember"); if Apple asks for a two-factor code again, the app is marked and the
user signs in from the window.
"""
from __future__ import annotations

import json
import logging
import threading
import time

from . import catalog, core
from .paths import DATA, SERVICE

log = logging.getLogger("dl.manager")

DAY = 86_400
VALID_S = 7 * DAY
RENEW_BEFORE = 2.5 * DAY
CHECK_EVERY_S = 20 * 60
SETTINGS = DATA / "settings.json"
INSTALLED = DATA / "installed.json"
APPLE_LIMIT = 3          # apps a free Apple Account may keep on one iPhone at a time


def _read(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write(path, value) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


class Manager:
    def __init__(self, listeners=None) -> None:
        self.settings: dict = {"apple_id": "", "remember": True, "autostart": True, **_read(SETTINGS, {})}
        self.installed: list[dict] = _read(INSTALLED, [])
        self.job: core.Job | None = None
        self.phase: dict | None = None        # downloading, before the job starts
        self.devices: list[dict] = []
        self.listeners = listeners or []
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ---------- state for the page ----------
    def attention(self) -> bool:
        return any(r.get("attention") for r in self.installed)

    def state(self) -> dict:
        with self._lock:
            now = time.time()
            installed = [{**r, "left_s": max(0, r.get("expires_at", 0) - now)} for r in self.installed]
            return {"settings": {k: self.settings.get(k) for k in ("apple_id", "remember", "autostart")},
                    "apps": catalog.APPS, "installed": installed, "devices": self.devices,
                    "job": self.job.snapshot() if self.job else None, "phase": self.phase,
                    "limit": APPLE_LIMIT, "busy": self.busy()}

    def busy(self) -> bool:
        return bool(self.phase) or bool(self.job and self.job.running)

    def _notify(self) -> None:
        for listener in self.listeners:
            try:
                listener(self)
            except Exception:  # noqa: BLE001
                log.exception("listener")

    # ---------- settings ----------
    def save_settings(self, **changes) -> None:
        with self._lock:
            self.settings.update({k: v for k, v in changes.items() if k in ("apple_id", "remember", "autostart")})
            _write(SETTINGS, self.settings)

    def sign_out(self) -> None:
        apple_id = self.settings.get("apple_id")
        if apple_id:
            core.run_simple(["forget", "--apple-id", apple_id, "--service", SERVICE])
        with self._lock:
            for r in self.installed:
                r["saved"] = False
            _write(INSTALLED, self.installed)
            self.save_settings(apple_id="")

    def forget_app(self, app_key: str, udid: str) -> None:
        with self._lock:
            self.installed = [r for r in self.installed if not (r["app"] == app_key and r["udid"] == udid)]
            _write(INSTALLED, self.installed)

    # ---------- devices ----------
    def refresh_devices(self) -> list[dict]:
        found = core.devices()
        with self._lock:
            self.devices = found
        return found

    # ---------- install / renew ----------
    def install(self, app_key: str, udid: str, apple_id: str, remember: bool, renewal: bool = False) -> str | None:
        """Starts an install; returns an error code, or None when it started."""
        app = catalog.BY_KEY.get(app_key)
        if app is None:
            return "unknown-app"
        with self._lock:
            if self.busy():
                return "busy"
            self.phase = {"app": app_key, "udid": udid, "step": "downloading", "progress": 0.0, "renewal": renewal}
            if not renewal:
                self.save_settings(apple_id=apple_id, remember=remember)
        threading.Thread(target=self._run, args=(app, udid, apple_id, remember, renewal), daemon=True).start()
        return None

    def _run(self, app, udid, apple_id, remember, renewal) -> None:
        def progress(value):
            with self._lock:
                if self.phase:
                    self.phase["progress"] = value
        try:
            ipa = catalog.fetch(app, progress)
        except Exception as error:  # noqa: BLE001
            log.warning("download %s: %s", app["key"], error)
            with self._lock:
                self.phase = {**(self.phase or {}), "error": f"download: {error}", "step": "failed"}
            self._mark(app["key"], udid, f"download: {error}") if renewal else None
            self._notify()
            threading.Timer(15, self._clear_phase).start()
            return
        with self._lock:
            self.phase = None
            self.job = core.Job(app["key"], udid, apple_id, ipa, SERVICE, remember=remember, saved=renewal,
                                on_end=lambda job: self._ended(job, app, remember, renewal))
        self._notify()

    def _clear_phase(self) -> None:
        with self._lock:
            if self.phase and self.phase.get("step") == "failed":
                self.phase = None

    def _mark(self, app_key, udid, attention) -> None:
        with self._lock:
            for r in self.installed:
                if r["app"] == app_key and r["udid"] == udid:
                    r["attention"] = attention
                    r["last_try"] = time.time()
            _write(INSTALLED, self.installed)

    def _ended(self, job: core.Job, app: dict, remember: bool, renewal: bool) -> None:
        snap = job.snapshot()
        if snap.get("done"):
            name = next((d.get("name") for d in self.devices if d.get("udid") == job.udid), None)
            now = time.time()
            with self._lock:
                self.installed = [r for r in self.installed if not (r["app"] == app["key"] and r["udid"] == job.udid)]
                self.installed.append({"app": app["key"], "udid": job.udid, "device": name, "apple_id": job.apple_id,
                                       "bundle_id": snap["done"].get("bundle_id"), "installed_at": now,
                                       "expires_at": now + VALID_S, "saved": bool(remember or renewal),
                                       "attention": None})
                _write(INSTALLED, self.installed)
            if not renewal:
                # Wi-Fi sync lets later renewals reach the iPhone without the cable.
                threading.Thread(target=core.run_simple, args=(["wifi", "--udid", job.udid],), daemon=True).start()
            if renewal:
                threading.Timer(10, self.renew_now).start()     # the next app that is due, if any
        elif renewal:
            self._mark(app["key"], job.udid, snap.get("error") or "failed")
        self._notify()

    def answer(self, payload: dict) -> None:
        if self.job and self.job.running:
            self.job.answer(payload)

    def cancel(self) -> None:
        if self.job:
            self.job.cancel()

    # ---------- renewals ----------
    def due(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        with self._lock:
            return sorted((r for r in self.installed
                           if r.get("saved") and r.get("expires_at", 0) - now < RENEW_BEFORE
                           and r.get("attention") != "needs-sign-in"),
                          key=lambda r: r.get("expires_at", 0))

    def renew_now(self) -> int:
        """Starts the most urgent renewal whose iPhone can be reached; returns how many are due."""
        due = self.due()
        if not due or self.busy():
            return len(due)
        reachable = {d["udid"] for d in self.refresh_devices()}
        for record in due:
            if record["udid"] in reachable:
                self.install(record["app"], record["udid"], record["apple_id"], True, renewal=True)
                break
        return len(due)

    def run_renewals(self) -> None:
        while not self._stop.wait(5):
            try:
                self.renew_now()
            except Exception:  # noqa: BLE001
                log.exception("renewal round")
            self._notify()
            if self._stop.wait(CHECK_EVERY_S):
                return

    def stop(self) -> None:
        self._stop.set()
        self.cancel()
