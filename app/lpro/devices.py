"""Saved phones: every phone the app has seen is kept by UDID with its name, so the window lists
them, marks the one online, and remembers which one was chosen.

A new phone is added once by cable (`add_by_cable`): it is paired if needed (the phone asks
"Trust"), Wi-Fi connections are turned on for this PC, the Developer Mode switch is made visible in
the phone's Settings, and the phone is saved; from then on Apple's service reaches it over Wi-Fi.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from pathlib import Path

log = logging.getLogger("lpro.devices")

ADD_WAIT_S = 90


class DeviceStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("devices"), list):
                return data
        except (OSError, ValueError):
            pass
        return {"selected": "", "devices": []}

    def _save(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def remember(self, info: dict) -> None:
        """Add or refresh a phone that was just seen (name and iOS kept when the new read lacks them)."""
        if not info or not info.get("udid"):
            return
        data = self.load()
        android = info.get("platform") == "android"
        for d in data["devices"]:
            if d["udid"] == info["udid"]:
                if info.get("name") and info["name"] != "iPhone":
                    d["name"] = info["name"]
                for key in ("ios", "os", "ip"):          # kept when the new read lacks them
                    if info.get(key):
                        d[key] = info[key]
                d["seen"] = time.time()
                break
        else:
            entry = {"udid": info["udid"], "name": info.get("name") or ("Android phone" if android else "iPhone"),
                     "ios": info.get("ios") or "", "seen": time.time()}
            if android:
                entry.update(platform="android", os=info.get("os") or "Android", ip=info.get("ip") or "")
            data["devices"].append(entry)
        if not data.get("selected"):
            data["selected"] = info["udid"]
        self._save(data)

    def androids(self) -> list[dict]:
        return [d for d in self.load()["devices"] if d.get("platform") == "android"]

    def platform(self, udid: str) -> str:
        """"android" or "ios" for a saved phone; "" when it is not saved."""
        for d in self.load()["devices"]:
            if d["udid"] == udid:
                return d.get("platform") or "ios"
        return ""

    def select(self, udid: str) -> dict:
        data = self.load()
        if not any(d["udid"] == udid for d in data["devices"]):
            raise ValueError("This phone is not saved")
        data["selected"] = udid
        self._save(data)
        return data

    def forget(self, udid: str) -> dict:
        data = self.load()
        data["devices"] = [d for d in data["devices"] if d["udid"] != udid]
        if data.get("selected") == udid:
            data["selected"] = data["devices"][0]["udid"] if data["devices"] else ""
        self._save(data)
        return data

    def selected(self) -> str:
        return self.load().get("selected") or ""


async def add_by_cable(store: DeviceStore, wait_s: float = ADD_WAIT_S) -> dict:
    """Wait for a phone on USB, pair it if needed, turn on Wi-Fi connections, save it."""
    from pymobiledevice3.lockdown import create_using_usbmux
    from pymobiledevice3.usbmux import list_devices

    until = time.time() + wait_s
    serial = None
    while time.time() < until:
        try:
            usb = [d for d in await list_devices() if str(d.connection_type).upper().startswith("USB")]
        except Exception:  # noqa: BLE001
            usb = []
        if usb:
            serial = usb[0].serial
            break
        await asyncio.sleep(2)
    if serial is None:
        raise RuntimeError("No iPhone was connected by cable within a minute and a half.")
    lockdown = None
    for _ in range(30):              # the phone may be waiting for "Trust"
        try:
            lockdown = await create_using_usbmux(serial=serial, autopair=True)
            break
        except Exception as error:  # noqa: BLE001
            log.info("pairing %s: %s", serial, error)
            await asyncio.sleep(2)
    if lockdown is None:
        raise RuntimeError("The iPhone is connected but did not accept the connection: unlock it and tap Trust.")
    try:
        await lockdown.set_value(True, domain="com.apple.mobile.wireless_lockdown", key="EnableWifiConnections")
        info = {"udid": serial, "name": lockdown.short_info.get("DeviceName") or "iPhone",
                "ios": lockdown.short_info.get("ProductVersion") or "", "developer_mode": True}
        try:
            info["developer_mode"] = bool(await lockdown.get_developer_mode_status())
            if not info["developer_mode"]:
                # Without Xcode the switch is hidden; this makes it appear in Settings.
                from pymobiledevice3.services.amfi import AmfiService
                await AmfiService(lockdown).reveal_developer_mode_option_in_ui()
        except Exception as error:  # noqa: BLE001
            log.info("developer mode check on %s: %s", serial, error)
    finally:
        with contextlib.suppress(Exception):
            await lockdown.close()
    store.remember(info)
    store.select(serial)
    return info
