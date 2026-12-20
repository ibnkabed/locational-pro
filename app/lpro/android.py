"""Location engine for Android 12 and later, through adb alone: nothing is installed on the phone.

1. Set: the shell is allowed the mock-location operation (`appops`), the platform's own test
   providers are added for `gps`, `network` and `fused` (`cmd location providers ...`, part of
   Android since version 12), and the location is set on each.
2. Hold: a small loop left running on the phone repeats the fix every second, so it stays fresh
   and survives the cable being unplugged or the PC's adb restarting.
3. Restore: the loop is stopped, the test providers are removed and the mock-location permission
   is put back; the phone reads its real position again and nothing is left on it.

The phone is authorised once by cable ("Allow USB debugging"). The app then switches it to adb over
Wi-Fi (port 5555), which lasts until the phone restarts; plugging the cable in again renews it.

adb itself: the one of an Android SDK already on this PC is used when there is one (two different
adb versions on one PC stop each other's server); otherwise Google's platform tools are downloaded
from Google into the app's data folder the first time an Android phone is added.
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

from .paths import DATA

log = logging.getLogger("lpro.android")

MIN_SDK = 31                      # Android 12: the first with `cmd location providers`
TCP_PORT = 5555
PROVIDERS = ("gps", "network", "fused")
HOLD_MARK = "lpro_hold"
_TOOLS_OS = "darwin" if sys.platform == "darwin" else "windows"
TOOLS_URL = f"https://dl.google.com/android/repository/platform-tools-latest-{_TOOLS_OS}.zip"
TOOLS_DIR = DATA / "platform-tools"
TOOL_FILES = ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll") if os.name == "nt" else ("adb",)
ADD_WAIT_S = 90
RECONNECT_EVERY_S = 15

WHY = {
    "adb": "The Android tools could not be started on this computer.",
    "android_none": "The Android phone is not visible. Unlock it and keep it on the same Wi-Fi network as this computer. "
                    "After the phone restarts, plug the cable in once: Locational Pro reaches it over Wi-Fi again.",
    "unauthorized": "The Android phone is connected but has not allowed this computer. Unlock it and tap Allow on "
                    "“Allow USB debugging”.",
}


class AdbError(RuntimeError):
    pass


# ---------- finding and running adb ----------
def _hidden() -> dict:
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0
    return {"creationflags": 0x08000000, "startupinfo": si}


def find_adb() -> tuple[str, bool]:
    """(path, own): the adb to use, and whether it is this app's own downloaded copy. ("", False) when none."""
    name = "adb.exe" if os.name == "nt" else "adb"
    forced = os.environ.get("LPRO_ADB")
    if forced and Path(forced).exists():
        return forced, False
    roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    if os.environ.get("LOCALAPPDATA"):
        roots.append(str(Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk"))
    for root in roots:
        if root and (Path(root) / "platform-tools" / name).exists():
            return str(Path(root) / "platform-tools" / name), False
    found = shutil.which("adb")
    if found:
        return found, False
    if (TOOLS_DIR / name).exists():
        return str(TOOLS_DIR / name), True
    return "", False


def download_tools(url: str = TOOLS_URL, target: Path = TOOLS_DIR) -> str:
    """Google's platform tools, from Google, into the data folder (adb and its two libraries only)."""
    request = urllib.request.Request(url, headers={"User-Agent": "LocationalPro"})
    with urllib.request.urlopen(request, timeout=120) as reply:
        raw = reply.read(60_000_000)
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for wanted in TOOL_FILES:
            data = archive.read("platform-tools/" + wanted)
            tmp = target / (wanted + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(target / wanted)
            if os.name != "nt":
                (target / wanted).chmod(0o755)
    return str(target / TOOL_FILES[0])


def parse_devices(text: str) -> list[dict]:
    """`adb devices -l` as [{transport, state, model}] (the header and daemon lines are skipped)."""
    found = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2 or line.startswith(("List of", "*")) or parts[1] not in (
                "device", "unauthorized", "offline", "authorizing", "connecting"):
            continue
        model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
        found.append({"transport": parts[0], "state": parts[1], "model": model.replace("_", " ")})
    return found


def is_network(transport: str) -> bool:
    return bool(re.match(r"^\d{1,3}(\.\d{1,3}){3}:\d+$", transport)) or "_adb-tls-connect" in transport


def parse_props(text: str) -> dict:
    """The output of the `getprop` lines sent by `_props` as serial, name, version and API level."""
    lines = [line.strip() for line in text.splitlines()]
    lines += [""] * (5 - len(lines))
    serial, brand, model, release, sdk = lines[:5]
    name = model if not brand or model.lower().startswith(brand.lower()) else f"{brand.capitalize()} {model}"
    return {"serial": serial, "name": name or "Android phone", "release": release,
            "sdk": int(sdk) if sdk.isdigit() else 0}


def parse_ip(text: str) -> str:
    """The phone's Wi-Fi address from `ip -f inet addr show wlan0`."""
    match = re.search(r"inet (\d{1,3}(?:\.\d{1,3}){3})/", text)
    return match.group(1) if match else ""


def set_script(lat: float, lon: float) -> str:
    where = f"{lat:.7f},{lon:.7f}"
    each = (f"cmd location providers set-test-provider-location $p --location {where} --accuracy 5")
    return "\n".join([
        f"pkill -f {HOLD_MARK} >/dev/null 2>&1",
        "appops set com.android.shell android:mock_location allow",
        "for p in " + " ".join(PROVIDERS) + "; do",
        "  cmd location providers add-test-provider $p --supportsAltitude --supportsSpeed --supportsBearing >/dev/null 2>&1",
        "  cmd location providers set-test-provider-enabled $p true >/dev/null 2>&1",
        "  " + each + " >/dev/null 2>&1",
        "done",
        f"nohup sh -c 'while true; do for p in {' '.join(PROVIDERS)}; do {each}; done; sleep 1; done # {HOLD_MARK}'"
        " >/dev/null 2>&1 </dev/null &",
        "sleep 1",
        "dumpsys location | grep -E 'last location=Location\\[gps ' | head -1",
        "exit 0",
        "",
    ])


def reset_script() -> str:
    return "\n".join([
        f"pkill -f {HOLD_MARK} >/dev/null 2>&1",
        "for p in " + " ".join(PROVIDERS) + "; do",
        "  cmd location providers remove-test-provider $p >/dev/null 2>&1",
        "done",
        "appops set com.android.shell android:mock_location default >/dev/null 2>&1",
        "echo restored",
        "exit 0",
        "",
    ])


def confirms(output: str, lat: float, lon: float) -> bool:
    """True when the phone's own report of its gps provider is the mock fix that was sent."""
    match = re.search(r"Location\[gps (-?\d+\.\d+),(-?\d+\.\d+)[^\]]*\bmock\b", output)
    return bool(match) and abs(float(match.group(1)) - lat) < 1e-4 and abs(float(match.group(2)) - lon) < 1e-4


class Android:
    """Every adb call of the app. One instance; calls are short and run in threads."""

    def __init__(self) -> None:
        self.adb, self.own = find_adb()
        self._props: dict[str, dict] = {}       # transport -> parse_props result, while it is online
        self._last_connect: dict[str, float] = {}

    # ---------- plumbing ----------
    def available(self) -> bool:
        if not self.adb:
            self.adb, self.own = find_adb()
        return bool(self.adb)

    def ensure_tools(self) -> None:
        if not self.available():
            log.info("downloading Android platform tools")
            download_tools()
            self.adb, self.own = find_adb()
            if not self.adb:
                raise AdbError("The Android platform tools could not be downloaded from Google.")

    def run(self, args: list[str], timeout: float = 20, stdin: str | None = None) -> str:
        if not self.adb:
            raise AdbError(WHY["adb"])
        try:
            # Bytes, not text: in text mode Windows would send the script's line ends as CR LF, and the
            # phone's shell would read every command with a stray CR.
            done = subprocess.run([self.adb, *args], input=(stdin or "").encode("utf-8"), capture_output=True,
                                  timeout=timeout, **_hidden())
        except (OSError, subprocess.TimeoutExpired) as error:
            raise AdbError(f"adb {args[0] if args else ''}: {error.__class__.__name__}") from error
        out = done.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
        if done.returncode != 0:
            err = done.stderr.decode("utf-8", "replace")
            raise AdbError((err.strip() or out.strip() or "adb failed").splitlines()[-1])
        return out

    def shell(self, transport: str, script: str, timeout: float = 30) -> str:
        # The script goes in through stdin, so the phone-side shell's command line is only "sh":
        # `pkill -f` on the hold loop's mark must not match the shell that runs it.
        return self.run(["-s", transport, "shell", "-T", "sh"], timeout=timeout, stdin=script)

    def props(self, transport: str) -> dict:
        if transport not in self._props:
            out = self.shell(transport, "getprop ro.serialno; getprop ro.product.brand; getprop ro.product.model; "
                                        "getprop ro.build.version.release; getprop ro.build.version.sdk\n", 15)
            self._props[transport] = parse_props(out)
        return self._props[transport]

    # ---------- discovery ----------
    def phones(self, known: list[dict] | None = None) -> tuple[list[dict], bool]:
        """(phones online, one waits for "Allow"). `known` are the saved Android phones: one that is
        not listed is tried again at its last Wi-Fi address."""
        listed = parse_devices(self.run(["devices", "-l"], 15))
        for gone in set(self._props) - {d["transport"] for d in listed if d["state"] == "device"}:
            self._props.pop(gone, None)
        phones: dict[str, dict] = {}
        for dev in listed:
            if dev["state"] != "device":
                continue
            try:
                p = self.props(dev["transport"])
            except AdbError as error:
                log.info("props of %s: %s", dev["transport"], error)
                continue
            serial = p["serial"] or dev["transport"]
            wifi = is_network(dev["transport"])
            if serial in phones and wifi:
                continue                              # the cable wins over Wi-Fi
            phones[serial] = {"udid": serial, "platform": "android", "name": p["name"],
                              "os": f"Android {p['release']}" if p["release"] else "Android", "sdk": p["sdk"],
                              "connection": "WiFi" if wifi else "USB", "transport": dev["transport"]}
        now = time.time()
        for saved in known or []:
            ip = saved.get("ip")
            if saved["udid"] in phones or not ip or now - self._last_connect.get(ip, 0) < RECONNECT_EVERY_S:
                continue
            self._last_connect[ip] = now
            try:
                self.run(["connect", f"{ip}:{TCP_PORT}"], 6)
            except AdbError as error:
                log.debug("connect %s: %s", ip, error)
        waiting = any(d["state"] in ("unauthorized", "authorizing") for d in listed)
        return list(phones.values()), waiting

    def wifi(self, transport: str) -> str:
        """Switch a cabled phone to adb over Wi-Fi as well; returns its address ("" when it has none)."""
        if is_network(transport) or transport.startswith("emulator-"):
            return ""
        ip = parse_ip(self.shell(transport, "ip -f inet addr show wlan0\n", 10))
        if not ip:
            return ""
        self.run(["-s", transport, "tcpip", str(TCP_PORT)], 15)
        time.sleep(2)
        try:
            self.run(["connect", f"{ip}:{TCP_PORT}"], 8)
        except AdbError as error:
            log.info("connect %s: %s", ip, error)
        return ip

    # ---------- the location ----------
    def set_location(self, transport: str, lat: float, lon: float) -> None:
        out = self.shell(transport, set_script(lat, lon))
        if not confirms(out, lat, lon):
            log.warning("set_location not confirmed: %s", out.strip()[-300:])
            raise AdbError("The Android phone did not accept the location. Check that USB debugging is on; some "
                           "phones also need “USB debugging (Security settings)” in Developer options.")

    def restore(self, transport: str) -> None:
        if "restored" not in self.shell(transport, reset_script()):
            raise AdbError("The Android phone did not confirm the restore.")

    def stop(self) -> None:
        """Stops the adb server when it is this app's own copy (an SDK's server is left to its owner)."""
        if self.adb and self.own:
            try:
                self.run(["kill-server"], 10)
            except AdbError:
                pass


async def add_by_cable(android: Android, store, wait_s: float = ADD_WAIT_S) -> dict:
    """Wait for an Android phone on the cable and its "Allow USB debugging", check its version,
    switch it to Wi-Fi too, save it."""
    await asyncio.to_thread(android.ensure_tools)
    until = time.time() + wait_s
    phone, waiting = None, False
    while time.time() < until:
        phones, waiting = await asyncio.to_thread(android.phones)
        cabled = [p for p in phones if p["connection"] == "USB"]
        if cabled:
            saved = {d["udid"] for d in store.load()["devices"]}
            phone = next((p for p in cabled if p["udid"] not in saved), cabled[0])
            break
        await asyncio.sleep(2)
    if phone is None:
        if waiting:
            raise RuntimeError("The Android phone is connected but did not allow this computer: unlock it and tap Allow "
                               "on “Allow USB debugging”.")
        raise RuntimeError("No Android phone was connected by cable within a minute and a half. Turn on "
                           "USB debugging first: Settings > Developer options.")
    if phone["sdk"] and phone["sdk"] < MIN_SDK:
        raise RuntimeError(f"{phone['os']} is not supported. Locational Pro needs Android 12 or later.")
    try:
        phone["ip"] = await asyncio.to_thread(android.wifi, phone["transport"])
    except AdbError as error:
        log.info("wifi switch on %s: %s", phone["udid"], error)
        phone["ip"] = ""
    store.remember(phone)
    store.select(phone["udid"])
    return phone
