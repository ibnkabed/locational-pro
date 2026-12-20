"""Access: the one-hour trial and the monthly license.

The app works only while it holds a fresh access token from the Locational Pro service. A token is
short-lived, bound to this PC, and signed (Ed25519); it is renewed in the background while the
subscription (or the trial hour) is running. The trial hour starts when the first paired phone is
seen, and is counted by the service, not by this PC's clock. A license key works on one PC only:
the first PC it is activated on.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config
from .paths import VERSION

log = logging.getLogger("lpro.license")

REFRESH_S = 300          # a held token is renewed this often
RETRY_S = 20             # while there is no access (offline, waiting)
RENEW_BEFORE_S = 120     # renew early when the token is about to end

MESSAGES = {
    "checking": "Checking access…",
    "licensed": "License active.",
    "trial": "Free trial running.",
    "trial_ready": "Your one-hour free trial starts when your phone is paired.",
    "trial_over": "The free trial has ended. Subscribe to keep using Locational Pro.",
    "key_invalid": "This license key is not valid.",
    "key_other_machine": "This license key is already used on another computer. A key works on one computer only.",
    "sub_inactive": "This subscription is no longer active. Renew it to keep using Locational Pro.",
    "too_many_tries": "Too many wrong keys. Wait an hour, then enter the key again.",
    "region": "Locational Pro is not available in your region.",
    "offline": "Locational Pro needs an internet connection. Check the connection; it retries by itself.",
    "update_required": "This version is no longer supported. Download the latest version.",
}


def machine_id() -> str:
    """A stable, anonymous id of this Windows installation (MachineGuid), or of this Mac (IOPlatformUUID)."""
    guid = ""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], capture_output=True, text=True,
                                 timeout=10).stdout
            guid = next((line.split("=", 1)[1].strip().strip('"') for line in out.splitlines()
                         if '"IOPlatformUUID"' in line), "")
        except Exception as error:  # noqa: BLE001
            log.warning("IOPlatformUUID unreadable: %s", error)
    else:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                guid = str(winreg.QueryValueEx(key, "MachineGuid")[0])
        except Exception as error:  # noqa: BLE001
            log.warning("MachineGuid unreadable: %s", error)
    if not guid:
        import uuid
        guid = f"node-{uuid.getnode():x}"
    return hashlib.sha256(("lpro-machine:" + guid).encode()).hexdigest()


def phone_id(udid: str) -> str:
    return hashlib.sha256(("lpro-phone:" + udid).encode()).hexdigest() if udid else ""


def _b64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def verify_token(token: str, public_key_b64: str) -> dict:
    """The token's payload when its signature is right; raises ValueError otherwise."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        body, signature = token.split(".", 1)
        key = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key_b64))
        key.verify(_b64(signature), body.encode())
        return json.loads(_b64(body))
    except (InvalidSignature, ValueError, TypeError) as error:
        raise ValueError("bad access token") from error


def http_post(url: str, payload: dict, timeout: float = 15) -> dict:
    request = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": f"LocationalPro/{VERSION}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            return json.loads(reply.read(100_000))
    except urllib.error.HTTPError as error:
        try:
            return json.loads(error.read(100_000))      # refusals carry a JSON reason
        except ValueError:
            raise OSError(f"HTTP {error.code}") from error


class License:
    def __init__(self, store: Path, cloud: str | None = None, public_key: str | None = None,
                 post=http_post, machine: str | None = None, clock=time.monotonic) -> None:
        self.store = store
        self.cloud = (cloud or config.CLOUD_URL).rstrip("/")
        self.public_key = public_key if public_key is not None else config.PUBLIC_KEY
        self.post = post
        self.machine = machine or machine_id()
        self.clock = clock
        self.status = "checking"
        self.kind = ""                       # "license" or "trial" while entitled
        self.buy_url = ""
        self._until: float | None = None     # on self.clock: when the held token ends
        self._ends: float | None = None      # on self.clock: when the trial hour (or paid period) ends
        self._checked = 0.0
        self.listeners: list = []
        self.key = self._load_key()

    # ---------- the stored key ----------
    def _load_key(self) -> str:
        try:
            return str(json.loads(self.store.read_text(encoding="utf-8")).get("key", ""))
        except (OSError, ValueError):
            return ""

    def _save_key(self, key: str) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        self.store.write_text(json.dumps({"key": key}), encoding="utf-8")

    # ---------- state ----------
    def entitled(self) -> bool:
        return self._until is not None and self.clock() < self._until

    def remaining(self) -> int:
        """Seconds left of the trial hour; 0 for a license or when nothing runs."""
        if self.kind != "trial" or self._ends is None or not self.entitled():
            return 0
        return max(0, int(self._ends - self.clock()))

    def view(self) -> dict:
        entitled = self.entitled()
        status = self.status
        if not entitled and status in ("licensed", "trial"):
            status = "offline"               # the token ran out and could not be renewed
        key = self.key
        return {"status": status, "entitled": entitled, "kind": self.kind if entitled else "",
                "remaining": self.remaining(), "message": MESSAGES.get(status, ""),
                "buy_url": self.buy_url, "has_key": bool(key),
                "key_hint": ("…" + key[-4:]) if len(key) >= 8 else "", "version": VERSION}

    def _notify(self) -> None:
        for listener in list(self.listeners):
            try:
                listener(self.view())
            except Exception:  # noqa: BLE001
                pass

    # ---------- talking to the service ----------
    def _apply(self, reply: dict) -> None:
        self.buy_url = str(reply.get("buy_url") or self.buy_url)
        if reply.get("ok"):
            payload = verify_token(str(reply.get("token", "")), self.public_key)
            now = float(reply["now"])
            if payload.get("m") != self.machine or float(payload["exp"]) <= now:
                raise ValueError("access token is not for this PC")
            self.kind = "trial" if payload.get("k") == "trial" else "license"
            self.status = "trial" if self.kind == "trial" else "licensed"
            self._until = self.clock() + (float(payload["exp"]) - now)
            ends = reply.get("trial_end") if self.kind == "trial" else None
            self._ends = self.clock() + (float(ends) - now) if ends else None
            return
        reason = str(reply.get("reason") or "offline")
        self.status = reason if reason in MESSAGES else "offline"
        if self.status != "offline":         # a refusal ends access at once; a hiccup does not
            self._until = None
            self.kind = ""

    def check_now(self, phone: str = "", start_trial: bool = False, key: str | None = None) -> dict:
        """One blocking round with the service (run it in a thread)."""
        self._checked = self.clock()
        body = {"machine": self.machine, "key": self.key if key is None else key, "phone": phone_id(phone),
                "start_trial": bool(start_trial), "version": VERSION}
        try:
            self._apply(self.post(self.cloud + "/api/check", body))
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.info("access check failed: %s: %s", error.__class__.__name__, error)
            if not self.entitled():
                self.status = "offline"
        self._notify()
        return self.view()

    def activate_now(self, key: str, phone: str = "") -> dict:
        key = key.strip()
        if not key:
            raise ValueError("Enter the license key from your Gumroad receipt.")
        view = self.check_now(phone=phone, key=key)
        if self.status == "licensed":
            self.key = key
            self._save_key(key)
            return self.view()
        # The key was refused: whatever ran before (the trial, or the saved key) keeps running,
        # and the answer still says why the key failed.
        return {**self.check_now(phone=phone), "status": view["status"], "message": view["message"]}

    def forget_key(self) -> None:
        self.key = ""
        self._save_key("")
        self._until, self.kind, self.status = None, "", "checking"

    # ---------- the background loop ----------
    def due(self) -> bool:
        since = self.clock() - self._checked
        if not self.entitled():
            return since >= RETRY_S
        return since >= REFRESH_S or (self._until - self.clock()) <= RENEW_BEFORE_S

    async def run(self, engine) -> None:
        """Keeps access fresh; starts the trial when the first paired phone is seen; returns the
        phone to its real location the moment access ends."""
        was_entitled = False
        while True:
            try:
                state = engine.state
                phone = (state.device or {}).get("udid", "") if (state.device and not state.why) else ""
                if self.status == "trial_ready" and phone:
                    await asyncio.to_thread(self.check_now, phone, True)
                elif self.status == "checking" or self.due():
                    await asyncio.to_thread(self.check_now, phone, False)
                entitled = self.entitled()
                if was_entitled and not entitled:
                    self._notify()
                    if state.simulated is not None or state.connected:
                        log.info("access ended: returning the real location")
                        await engine.reset()
                was_entitled = entitled
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("access loop")
            await asyncio.sleep(2)
