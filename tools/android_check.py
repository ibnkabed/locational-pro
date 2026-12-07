"""Checks the Android side against a real Android system (an emulator in CI, or a phone on adb).

Drives the app's own engine: add the phone, move it, move it again, restore it, and after each step
asks the phone itself (dumpsys, the process list, appops) what state it is in.
Run: python tools/android_check.py     (exit 0 = every check held)
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
os.environ.setdefault("LPRO_DATA", tempfile.mkdtemp(prefix="lpro-android-check-"))

from lpro import android as droid  # noqa: E402
from lpro import engine as engine_mod  # noqa: E402
from lpro.devices import DeviceStore  # noqa: E402

PARIS = (48.8584, 2.2945)
TOKYO = (35.6586, 139.7454)
failures: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS  " if ok else "FAIL  ") + name + (("   " + detail) if detail and not ok else ""), flush=True)
    if not ok:
        failures.append(name)


class NoApple:
    healing = False

    async def observe(self, why):
        pass


def mock_fixes(dump: str) -> dict[str, tuple[float, float]]:
    """provider -> (lat, lon) for every provider whose last location is a mock fix."""
    found = {}
    for provider, lat, lon in re.findall(r"last location=Location\[(\w+) (-?\d+\.\d+),(-?\d+\.\d+)[^\]]*\bmock\b", dump):
        found[provider] = (float(lat), float(lon))
    return found


def near(fix, place) -> bool:
    return fix is not None and abs(fix[0] - place[0]) < 1e-4 and abs(fix[1] - place[1]) < 1e-4


async def main() -> int:
    android = droid.Android()
    check("adb found", android.available(), "no adb on this machine")
    if not android.available():
        return 1
    store = DeviceStore(Path(os.environ["LPRO_DATA"]) / "devices.json")
    phone = await droid.add_by_cable(android, store, wait_s=60)
    print(f"phone: {phone['name']} · {phone['os']} (API {phone['sdk']}) on {phone['transport']}", flush=True)
    check("phone saved as Android", store.platform(phone["udid"]) == "android")
    transport = phone["transport"]
    sh = lambda script: android.shell(transport, script + "\n")  # noqa: E731

    engine = engine_mod.LocationEngine(apple_watch=NoApple())
    engine.store = store
    engine.android = android

    state = await engine.refresh_device()
    check("engine sees the phone", bool(state["device"]) and state["why"] == "", str(state))

    state = await engine.teleport(*PARIS)
    check("teleport reports fixed", state["mode"] == "fixed")
    fixes = mock_fixes(sh("dumpsys location"))
    for provider in droid.PROVIDERS:
        check(f"{provider} reports the mock fix", near(fixes.get(provider), PARIS), str(fixes))
    check("one hold loop runs", sh(f"pgrep -f {droid.HOLD_MARK} | wc -l").strip() == "1")

    android.run(["kill-server"])                      # the PC side goes away; the phone must keep the fix
    time.sleep(2)
    android.run(["start-server"], 30)
    android.run(["wait-for-device"], 60)
    android._props.clear()
    first = sh("dumpsys location | grep -E 'last location=Location\\[gps '")
    time.sleep(4)
    second = sh("dumpsys location | grep -E 'last location=Location\\[gps '")
    check("the fix is still held after adb restarted", near(mock_fixes(second).get("gps"), PARIS), second)
    check("the held fix keeps being renewed", first != second, first)

    state = await engine.teleport(*TOKYO)
    time.sleep(3)
    fixes = mock_fixes(sh("dumpsys location"))
    check("second place replaces the first", near(fixes.get("gps"), TOKYO) and near(fixes.get("fused"), TOKYO), str(fixes))
    check("still one hold loop", sh(f"pgrep -f {droid.HOLD_MARK} | wc -l").strip() == "1")

    state = await engine.reset()
    check("reset reports real", state["mode"] == "real" and state["error"] == "", str(state))
    time.sleep(2)
    dump = sh("dumpsys location")
    check("no provider is a test provider any more", not re.search(r"(gps|network|fused) provider \[mock\]", dump))
    check("the hold loop is gone", sh(f"pgrep -f {droid.HOLD_MARK} | wc -l").strip() == "0")
    check("mock-location permission is put back", "allow" not in sh("appops get com.android.shell android:mock_location"))

    print(("ALL CHECKS HELD" if not failures else f"{len(failures)} FAILED: " + "; ".join(failures)), flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
