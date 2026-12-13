"""The Locational phone app, for subscribers: installed from this PC on the phone itself.

iPhone: the app is fetched from the Locational Pro service (only with an active license key), the PC's pairing
record with that iPhone is put inside it (the app talks to the phone's own services with it), and the signing
engine (dlcore.exe, shared with Downloadal) signs it with the user's free Apple Account and installs it. Apple
makes such an install work for 7 days, so it is renewed here while the subscription runs; when the subscription
ends, renewals stop and the app stops opening within the week.

Android: the app is fetched the same way and installed with adb, then allowed as the phone's mock location app.

The pass: both apps change the location only while they hold a pass from the service (/api/phone-pass), signed and
valid 3 days. The first one is given here at install (inside the iPhone app's bundle; to the Android app by an adb
broadcast); the app renews it online by itself about once a day, and the service refuses once the subscription ends.
When the license here is no longer active and the phone is connected, the app is removed from it.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import plistlib
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .paths import DATA, ROOT, VERSION

log = logging.getLogger("lpro.phone_app")

SERVICE = "LocationalPro"                 # where dlcore keeps its sign-in in Windows Credential Manager
PACKAGE = "io.github.ibnkabed.locational"
DAY = 86_400
VALID_S = 7 * DAY
RENEW_BEFORE = 2.5 * DAY
RECORDS = DATA / "phone-app.json"
CACHE = DATA / "phone-app"
NO_WINDOW = 0x08000000
PASS_ACTION = PACKAGE + ".PASS"
PASS_PUSH_S = DAY                         # an Android phone seen here gets a fresh pass this often
# The license states that mean «no subscription here any more» (not «offline» or «checking»): the app is removed.
LAPSED = {"sub_inactive", "key_invalid", "key_other_machine", "region", "trial", "trial_ready", "trial_over"}
PAIR_KEYS = ("HostCertificate", "HostPrivateKey", "RootCertificate", "SystemBUID", "HostID")

REFUSED = {
    "license_needed": "The Locational phone app comes with the subscription. Enter your license key first.",
    "key_invalid": "This license key is not valid.",
    "key_other_machine": "This license key is already used on another PC.",
    "sub_inactive": "This subscription is no longer active.",
    "region": "Locational Pro is not available in your region.",
    "update_required": "Update Locational Pro first.",
    "not_ready": "The phone app is not available yet. Try again later.",
}


def core_exe() -> Path:
    for candidate in (ROOT / "bin" / "dlcore.exe", ROOT.parent / "core" / "target" / "release" / "dlcore.exe"):
        if candidate.exists():
            return candidate
    return ROOT / "bin" / "dlcore.exe"


# ---------- the app's file from the service ----------
def fetch(cloud: str, machine: str, key: str, platform: str) -> Path:
    """Downloads the phone app for `platform` ("ios" or "android"); the service checks the license first."""
    if not key:
        raise PermissionError(REFUSED["license_needed"])
    body = json.dumps({"machine": machine, "key": key, "version": VERSION, "platform": platform}).encode()
    request = urllib.request.Request(cloud.rstrip("/") + "/api/phone-app", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": f"LocationalPro/{VERSION}"})
    try:
        response = urllib.request.urlopen(request, timeout=120)
    except urllib.error.HTTPError as error:
        try:
            reason = json.loads(error.read() or b"{}").get("reason", "")
        except ValueError:
            reason = ""
        raise PermissionError(REFUSED.get(reason, f"The service refused the download ({error.code}).")) from error
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / ("Locational.ipa" if platform == "ios" else "Locational.apk")
    expected = (response.headers.get("x-checksum-sha256") or "").lower()
    sha = hashlib.sha256()
    tmp = target.with_suffix(".part")
    with response, open(tmp, "wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
            sha.update(chunk)
    if expected and sha.hexdigest() != expected:
        tmp.unlink(missing_ok=True)
        raise ValueError("The downloaded app is damaged. Try again.")
    tmp.replace(target)
    return target


def get_pass(cloud: str, machine: str, key: str, platform: str) -> str:
    """A fresh pass for the phone app; the service checks the license first."""
    if not key:
        raise PermissionError(REFUSED["license_needed"])
    body = json.dumps({"machine": machine, "key": key, "version": VERSION, "platform": platform}).encode()
    request = urllib.request.Request(cloud.rstrip("/") + "/api/phone-pass", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": f"LocationalPro/{VERSION}"})
    try:
        with urllib.request.urlopen(request, timeout=30) as reply:
            answer = json.loads(reply.read(100_000))
    except urllib.error.HTTPError as error:
        try:
            answer = json.loads(error.read(100_000) or b"{}")
        except ValueError:
            answer = {}
    if not answer.get("ok") or not isinstance(answer.get("pass"), str):
        reason = answer.get("reason", "")
        raise PermissionError(REFUSED.get(reason, "The service could not give the app its pass. Try again."))
    return answer["pass"]


# ---------- iPhone ----------
async def pairing_record(udid: str) -> bytes:
    """This PC's pairing record with the iPhone, as the app reads it (pairing.plist)."""
    from pymobiledevice3.lockdown import create_using_usbmux

    lockdown = await create_using_usbmux(serial=udid, autopair=False)
    record = dict(lockdown.pair_record or {})
    missing = [k for k in PAIR_KEYS if k not in record]
    if missing:
        raise RuntimeError("This iPhone's pairing is incomplete. Add it again by cable (the phone+ button).")
    record["UDID"] = udid
    return plistlib.dumps(record)


def with_pairing(ipa: Path, record: bytes, out: Path, pass_token: str = "") -> Path:
    """A copy of the app with the pairing record (and its first pass) inside its bundle. Deleted after signing."""
    with zipfile.ZipFile(ipa) as src:
        info = next((n for n in src.namelist() if n.startswith("Payload/") and n.endswith(".app/Info.plist")
                     and n.count("/") == 2), None)
        if info is None:
            raise ValueError("The downloaded app is not an iPhone app.")
        folder = info[: -len("Info.plist")]
        entry, pass_entry = folder + "pairing.plist", folder + "pass.txt"
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
            for item in src.infolist():
                if item.filename not in (entry, pass_entry):
                    dst.writestr(item, src.read(item.filename))
            dst.writestr(entry, record)
            if pass_token:
                dst.writestr(pass_entry, pass_token)
    return out


class Job:
    """dlcore's install conversation (the same JSON lines as Downloadal's)."""

    def __init__(self, udid: str, apple_id: str, ipa: Path, remember: bool, saved: bool, on_end=None) -> None:
        self.udid, self.apple_id, self.ipa = udid, apple_id, ipa
        self.state: dict = {"platform": "ios", "step": "starting", "progress": 0.0, "ask": None, "error": None, "done": None}
        self.on_end = on_end
        args = [str(core_exe()), "install", "--udid", udid, "--ipa", str(ipa), "--apple-id", apple_id, "--service", SERVICE]
        if remember:
            args.append("--remember")
        if saved:
            args.append("--saved")
        self.proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=NO_WINDOW)
        self._lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._drain, daemon=True).start()

    @property
    def running(self) -> bool:
        return self.proc.poll() is None

    def _drain(self) -> None:
        for raw in self.proc.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if line and "password" not in line.lower():
                log.info("dlcore: %s", line[:400])

    def _read(self) -> None:
        for raw in self.proc.stdout:
            try:
                event = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            kind = event.get("event")
            with self._lock:
                if kind == "password":
                    self.state["ask"] = {"kind": "password"}
                elif kind == "2fa":
                    self.state["ask"] = {"kind": "2fa", **{k: event.get(k) for k in ("sms", "error", "numbers", "selected")}}
                elif kind == "needs-sign-in":
                    self.state["error"] = "needs-sign-in"
                elif kind == "status":
                    self.state["step"], self.state["ask"] = event.get("step"), None
                elif kind == "progress":
                    self.state["progress"] = float(event.get("value") or 0)
                elif kind == "error":
                    self.state["error"] = self.state["error"] or event.get("message")
                elif kind == "done":
                    self.state["done"] = event
        self.proc.wait()
        with self._lock:
            if not self.state["done"] and not self.state["error"]:
                self.state["error"] = "The signing engine stopped."
            self.state["ask"] = None
        try:
            self.ipa.unlink(missing_ok=True)          # the copy holds the pairing keys
        except OSError:
            pass
        if self.on_end:
            self.on_end(self)

    def answer(self, payload: dict) -> None:
        with self._lock:
            self.state["ask"] = None
        try:
            self.proc.stdin.write((json.dumps(payload) + "\n").encode())
            self.proc.stdin.flush()
        except OSError:
            pass

    def cancel(self) -> None:
        if self.running:
            self.answer({"abort": True})
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self.state)


class PhoneApp:
    """Installs and renews the Locational phone app. One job at a time."""

    def __init__(self, license, android=None) -> None:
        self.license = license
        self.android = android
        self.job: Job | None = None
        self.phase: dict | None = None
        self._lock = threading.RLock()
        try:
            self.records: list[dict] = json.loads(RECORDS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.records = []

    def _save(self) -> None:
        DATA.mkdir(parents=True, exist_ok=True)
        RECORDS.write_text(json.dumps(self.records, indent=2), encoding="utf-8")

    def busy(self) -> bool:
        return bool(self.phase and not self.phase.get("error") and not self.phase.get("done")) or bool(self.job and self.job.running)

    def view(self) -> dict:
        now = time.time()
        job = self.job.snapshot() if self.job else None
        return {"phase": self.phase, "job": job, "busy": self.busy(),
                "installed": [{**r, "left_s": max(0, r.get("expires_at", 0) - now)} for r in self.records]}

    def _record(self, udid: str) -> dict | None:
        return next((r for r in self.records if r["udid"] == udid), None)

    # ---------- iPhone ----------
    def install_ios(self, udid: str, apple_id: str, remember: bool, renewal: bool = False) -> None:
        with self._lock:
            if self.busy():
                raise RuntimeError("An install is already running.")
            if not self.license.entitled() or self.license.kind != "license":
                raise PermissionError(REFUSED["license_needed"])
            self.phase = {"platform": "ios", "step": "downloading", "renewal": renewal}
        threading.Thread(target=self._ios, args=(udid, apple_id, remember, renewal), daemon=True).start()

    def _ios(self, udid, apple_id, remember, renewal) -> None:
        try:
            ipa = fetch(self.license.cloud, self.license.machine, self.license.key, "ios")
            with self._lock:
                self.phase["step"] = "pairing"
            record = asyncio.run(pairing_record(udid))
            token = get_pass(self.license.cloud, self.license.machine, self.license.key, "ios")
            ready = with_pairing(ipa, record, CACHE / "Locational-paired.ipa", token)
        except Exception as error:  # noqa: BLE001
            log.warning("phone app (ios): %s", error)
            with self._lock:
                self.phase = {**(self.phase or {}), "error": str(error) or error.__class__.__name__}
            if renewal:
                self._mark(udid, str(error))
            return
        with self._lock:
            self.phase = None
            self.job = Job(udid, apple_id, ready, remember=remember, saved=renewal,
                           on_end=lambda job: self._ios_end(job, remember or renewal, renewal))

    def _ios_end(self, job: Job, saved: bool, renewal: bool) -> None:
        snap = job.snapshot()
        with self._lock:
            if snap.get("done"):
                now = time.time()
                self.records = [r for r in self.records if r["udid"] != job.udid]
                self.records.append({"udid": job.udid, "platform": "ios", "apple_id": job.apple_id, "saved": saved,
                                     "bundle_id": snap["done"].get("bundle_id") or "",
                                     "installed_at": now, "expires_at": now + VALID_S, "attention": None})
                self._save()
            elif renewal:
                self._mark(job.udid, snap.get("error") or "failed")

    def _mark(self, udid: str, why: str) -> None:
        with self._lock:
            record = self._record(udid)
            if record:
                record["attention"] = why
                self._save()

    def answer(self, payload: dict) -> None:
        if self.job and self.job.running:
            self.job.answer(payload)

    def cancel(self) -> None:
        if self.job:
            self.job.cancel()

    def clear(self) -> None:
        with self._lock:
            if not self.busy():
                self.phase = None
                self.job = None

    def renew_due(self, online: list[str]) -> bool:
        """Starts one renewal of an iPhone app that is close to Apple's 7 days, while the license is active."""
        if self.busy() or not self.license.entitled() or self.license.kind != "license":
            return False
        now = time.time()
        for record in sorted(self.records, key=lambda r: r.get("expires_at", 0)):
            if (record.get("platform") == "ios" and record.get("saved") and record["udid"] in online
                    and record.get("attention") != "needs-sign-in" and record.get("expires_at", 0) - now < RENEW_BEFORE
                    and now - record.get("last_try", 0) > 3600):
                record["last_try"] = now
                self._save()
                self.install_ios(record["udid"], record["apple_id"], True, renewal=True)
                return True
        return False

    def forget_sign_in(self) -> None:
        for record in self.records:
            if record.get("apple_id"):
                subprocess.run([str(core_exe()), "forget", "--apple-id", record["apple_id"], "--service", SERVICE],
                               capture_output=True, timeout=30, creationflags=NO_WINDOW)
            record["saved"] = False
        self._save()

    # ---------- Android ----------
    def install_android(self, transport: str, udid: str) -> None:
        with self._lock:
            if self.busy():
                raise RuntimeError("An install is already running.")
            if not self.license.entitled() or self.license.kind != "license":
                raise PermissionError(REFUSED["license_needed"])
            if self.android is None:
                raise RuntimeError("Android support is not available.")
            self.phase = {"platform": "android", "step": "downloading"}
        threading.Thread(target=self._android, args=(transport, udid), daemon=True).start()

    def _android(self, transport: str, udid: str) -> None:
        try:
            apk = fetch(self.license.cloud, self.license.machine, self.license.key, "android")
            with self._lock:
                self.phase["step"] = "installing"
            self.android.ensure_tools()
            self.android.run(["-s", transport, "install", "-r", str(apk)], timeout=180)
            # The app feeds the phone's location as its mock location app (Developer options).
            self.android.run(["-s", transport, "shell", "appops", "set", PACKAGE, "android:mock_location", "allow"], timeout=20)
            self._push_pass(transport)
            self.android.run(["-s", transport, "shell", "monkey", "-p", PACKAGE, "-c",
                              "android.intent.category.LAUNCHER", "1"], timeout=20)
        except Exception as error:  # noqa: BLE001
            log.warning("phone app (android): %s", error)
            with self._lock:
                self.phase = {**(self.phase or {}), "error": str(error) or error.__class__.__name__}
            return
        with self._lock:
            self.records = [r for r in self.records if r["udid"] != udid]
            self.records.append({"udid": udid, "platform": "android", "installed_at": time.time(), "pass_at": time.time()})
            self._save()
            self.phase = {"platform": "android", "step": "done", "done": True}

    def _push_pass(self, transport: str) -> None:
        """Gives the Android app a fresh pass (a broadcast only this app's receiver takes; it checks the signature)."""
        token = get_pass(self.license.cloud, self.license.machine, self.license.key, "android")
        self.android.run(["-s", transport, "shell", "am", "broadcast", "-f", "32", "-a", PASS_ACTION,
                          "-n", f"{PACKAGE}/.PassReceiver", "--es", "pass", token], timeout=20)

    # ---------- upkeep: fresh passes while subscribed, removal once not ----------
    def lapsed(self) -> bool:
        return self.license.status in LAPSED and not (self.license.entitled() and self.license.kind == "license")

    def upkeep(self, ios_online: list[str], androids: list[dict]) -> list[str]:
        """Run every few minutes with the phones seen now. Returns what it did (for the log and the tests)."""
        done: list[str] = []
        if self.busy() or not self.records:
            return done
        by_udid = {p["udid"]: p.get("transport") for p in androids if p.get("transport")}
        if self.lapsed():
            for record in list(self.records):
                try:
                    if record.get("platform") == "android" and record["udid"] in by_udid:
                        self.android.run(["-s", by_udid[record["udid"]], "uninstall", PACKAGE], timeout=60)
                    elif record.get("platform") == "ios" and record["udid"] in ios_online and record.get("bundle_id"):
                        asyncio.run(uninstall_ios(record["udid"], record["bundle_id"]))
                    else:
                        continue
                except Exception as error:  # noqa: BLE001
                    log.warning("phone app removal: %s", error)
                    continue
                with self._lock:
                    self.records = [r for r in self.records if r is not record]
                    self._save()
                done.append("removed " + record["platform"])
            return done
        if not (self.license.entitled() and self.license.kind == "license"):
            return done
        now = time.time()
        for record in self.records:
            if record.get("platform") == "android" and record["udid"] in by_udid and now - record.get("pass_at", 0) > PASS_PUSH_S:
                try:
                    self._push_pass(by_udid[record["udid"]])
                except Exception as error:  # noqa: BLE001
                    log.info("phone app pass: %s", error)
                    continue
                record["pass_at"] = now
                self._save()
                done.append("pass android")
        return done


async def uninstall_ios(udid: str, bundle_id: str) -> None:
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.services.installation_proxy import InstallationProxyService

    lockdown = await create_using_usbmux(serial=udid, autopair=False)
    await InstallationProxyService(lockdown=lockdown).uninstall(bundle_id)
