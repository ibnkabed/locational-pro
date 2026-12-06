"""Keeps Apple's device service able to see the phone.

With the Apple Devices app, Apple's service on the PC is `AppleMobileDeviceProcess`, part of that
app and not a Windows service. It can stop seeing a phone that is on the same Wi-Fi and advertising
itself over Bonjour: either it is not running at all, or it runs with an empty device list.
Restarting it fixes both, and the only start Windows allows is opening Apple Devices.

So while the app looks for the phone:
- the service is down -> heal at once;
- the service is up, sees no phone, but a paired phone advertises `_apple-mobdev2` -> heal after
  `MISSING_GRACE_S` (a fresh service needs about a minute to pick a Wi-Fi phone up); the grace
  starts over only after `SILENT_RESET` silent Bonjour browses in a row, not after one;
- at most one heal per `HEAL_EVERY_S`.
Heal = stop `AppleMobileDeviceProcess`, open Apple Devices, then close its window again unless it
was already open. Every loss, heal and return is one line in `logs/apple-service.log`.
"""
from __future__ import annotations

import asyncio
import glob
import json
import logging
import os
import plistlib
import subprocess
import time
from pathlib import Path

log = logging.getLogger("lpro.apple")

MISSING_GRACE_S = 60
HEAL_EVERY_S = 300
SILENT_RESET = 3   # silent browses in a row before the grace starts over (phone really gone)
SERVICE_EXE = "AppleMobileDeviceProcess.exe"
APP_EXE = "AppleDevices.exe"
APP_AUMID = r"shell:AppsFolder\AppleInc.AppleDevices_nzyj5cx40ttqa!App"
PAIR_DIR = r"C:\ProgramData\Apple\Lockdown"
from .paths import LOGS  # noqa: E402

EVENTS = LOGS / "apple-service.log"

CREATE_NO_WINDOW = 0x08000000


def _hidden() -> dict:
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {"creationflags": CREATE_NO_WINDOW, "startupinfo": si}


def _run(args: list[str]) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=20, **_hidden()).stdout
    except Exception as error:  # noqa: BLE001
        log.warning("%s failed: %s", args[0], error)
        return ""


def running(exe: str) -> bool:
    # CSV: the table form cuts image names at 25 characters ("AppleMobileDeviceProcess.").
    return f'"{exe.lower()}"' in _run(["tasklist", "/FI", f"IMAGENAME eq {exe}", "/NH", "/FO", "CSV"]).lower()


def paired_macs(pair_dir: str = PAIR_DIR) -> set[str]:
    """WiFi MAC of every phone paired with this PC (its Bonjour name starts with it)."""
    macs = set()
    for f in glob.glob(os.path.join(pair_dir, "*.plist")):
        try:
            with open(f, "rb") as fh:
                mac = plistlib.load(fh).get("WiFiMACAddress")
        except Exception:  # noqa: BLE001
            continue
        if mac:
            macs.add(str(mac).lower())
    return macs


def advertising(instances, macs: set[str]) -> bool:
    """True when a paired phone is among the `_apple-mobdev2` Bonjour instances."""
    for inst in instances:
        name = str(getattr(inst, "instance", inst)).lower()
        if name.split("@", 1)[0] in macs:
            return True
    return False


class AppleServiceWatch:
    def __init__(self) -> None:
        self.missing_since: float | None = None   # paired phone advertising, service blind
        self.silent = 0                            # Bonjour browses in a row without the phone
        self.last_heal = 0.0
        self.healing = False
        self.lost_at: float | None = None          # when the phone was last lost
        self.last_why = ""

    # ---------- the event log ----------
    def event(self, kind: str, **extra) -> None:
        line = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "event": kind, **extra}
        log.info("apple service: %s %s", kind, extra or "")
        try:
            EVENTS.parent.mkdir(parents=True, exist_ok=True)
            with EVENTS.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            pass

    # ---------- called after every discovery ----------
    async def observe(self, why: str) -> None:
        """`why` is the engine's reason: "" seen, "service" down, "none" not listed, "locked"."""
        now = time.time()
        if why in ("", "locked"):
            if self.lost_at is not None:
                self.event("back", after_s=round(now - self.lost_at), during_heal=self.healing)
            self.lost_at, self.missing_since, self.last_why = None, None, why
            return
        if self.lost_at is None or why != self.last_why:
            self.event("lost", why=why)
            self.lost_at = self.lost_at or now
        self.last_why = why
        if self.healing or now - self.last_heal < HEAL_EVERY_S:
            return
        if why == "service":
            self._start_heal("service-down")
            return
        if not await self._phone_advertising():
            # One silent Bonjour browse (3 s, easily missed on a busy PC) must not restart the grace.
            self.silent += 1
            if self.silent >= SILENT_RESET:
                self.missing_since = None
            return
        self.silent = 0
        if self.missing_since is None:
            self.missing_since = now
            self.event("advertising-but-unseen")
        elif now - self.missing_since >= MISSING_GRACE_S:
            self._start_heal("advertising-but-unseen")

    async def _phone_advertising(self) -> bool:
        try:
            from pymobiledevice3.bonjour import browse_mobdev2
            instances = await browse_mobdev2(timeout=3)
        except Exception as error:  # noqa: BLE001
            log.info("bonjour browse failed: %s", error)
            return False
        return advertising(instances, paired_macs())

    def _start_heal(self, reason: str) -> None:
        self.healing, self.last_heal, self.missing_since = True, time.time(), None
        asyncio.get_running_loop().create_task(self._heal(reason))

    async def _heal(self, reason: str) -> None:
        # Both ends are logged: a phone that is "back" between them came back by this heal.
        self.event("heal-start", reason=reason)
        try:
            ok = await asyncio.to_thread(self.restart_service)
            self.event("heal", reason=reason, ok=ok)
        finally:
            self.healing = False

    # ---------- the restart itself ----------
    def restart_service(self) -> bool:
        app_was_open = running(APP_EXE)
        _run(["taskkill", "/F", "/IM", SERVICE_EXE])
        time.sleep(2)
        _run(["explorer.exe", APP_AUMID])          # the only start Windows allows
        for _ in range(30):
            time.sleep(1)
            if running(SERVICE_EXE) and running(APP_EXE):
                break
        if not app_was_open:
            time.sleep(5)                           # let the service settle before the window goes
            _run(["taskkill", "/IM", APP_EXE])
            time.sleep(3)
            if running(APP_EXE):
                _run(["taskkill", "/F", "/IM", APP_EXE])
        return running(SERVICE_EXE)
