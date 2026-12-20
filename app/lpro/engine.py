"""Location engine. This file holds the iPhone side (iOS 17.4+, Apple's own developer services) and
hands an Android phone to `lpro.android` (Android 12+, adb): the phone chosen in the list decides.

The iPhone side:

1. Set: a userspace tunnel to the phone (CoreDeviceProxy), then the instruments hub
   (`com.apple.instruments.dtservicehub`), channel `LocationSimulation`,
   selector `simulateLocationWithLatitude:longitude:`.
2. Hold: find `/usr/libexec/locationd` in the running processes and send it signal 19, so the
   simulated fix is not dropped.
3. Restore: `stopLocationSimulation`, then restart locationd; it reads the real GPS from scratch
   and nothing is left of the simulated fix.

pymobiledevice3 supplies the no-admin tunnel that reaches the phone over Wi-Fi after it was paired
once by cable. Its TCP stack is a process-global singleton, so this module owns exactly one tunnel.
The developer services exist only while Developer Mode is on and the Developer Disk Image is
mounted; the image is mounted here when the services are missing.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from dataclasses import dataclass, field

from . import android as droid

log = logging.getLogger("lpro.engine")

LOCATIOND = "/usr/libexec/locationd"
HOLD_SIGNAL = 19
MIN_IOS = (17, 4)


@dataclass
class State:
    device: dict | None = None          # name, udid, ios, connection
    connected: bool = False             # instruments channels open
    simulated: tuple[float, float] | None = None
    error: str = ""
    why: str = ""                       # why the phone is not seen (see WHY), "" when it is
    changed_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict:
        return {
            "device": self.device,
            "connected": self.connected,
            "simulated": list(self.simulated) if self.simulated else None,
            "mode": "fixed" if self.simulated else "real",
            "error": self.error,
            "why": self.why,
            "hint": WHY.get(self.why) or droid.WHY.get(self.why, ""),
            "changed_at": self.changed_at,
        }


WHY = {
    "service": "Apple's device service is not running on this PC. Install or open the Apple Devices app "
               "(Microsoft Store); Locational Pro restarts the service by itself when it can.",
    "none": "No iPhone is visible. Unlock its screen and make sure it is on the same Wi-Fi network as this computer. "
            "A new iPhone must be added once by cable with the phone+ button.",
    "locked": "The iPhone is visible but refused the connection. Unlock its screen, and tap Trust if it asks.",
}


def ios_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for piece in (version or "").split("."):
        if not piece.isdigit():
            break
        parts.append(int(piece))
    return tuple(parts)


def supported(version: str) -> bool:
    """True for iOS 17.4 and later; an unknown version is given the benefit of the doubt."""
    found = ios_tuple(version)
    return not found or found >= MIN_IOS


def locationd_pid(processes: list[dict]) -> int | None:
    """Pid of locationd in a `runningProcesses` reply (matched by its real path, then by name)."""
    for p in processes:
        if str(p.get("realAppName", "")) == LOCATIOND:
            return int(p["pid"])
    for p in processes:
        if str(p.get("name", "")) == "locationd":
            return int(p["pid"])
    return None


def explain(error: BaseException) -> str:
    """A message the user can act on, for the failures a new phone usually shows."""
    name = error.__class__.__name__
    if name == "DeveloperModeIsNotEnabledError":
        return ("Developer Mode is off on the iPhone. Open Settings > Privacy & Security > Developer Mode, "
                "turn it on, and let the iPhone restart.")
    if name in ("PasswordRequiredError", "NotTrustedError", "PairingDialogResponsePendingError"):
        return "Unlock the iPhone and tap Trust, then try again."
    if name in ("NotPairedError", "UserDeniedPairingError", "InvalidHostIDError", "FatalPairingError"):
        return "This iPhone is not paired with this computer. Add it by cable with the phone+ button."
    if name == "DeveloperDiskImageNotFoundError":
        return "The developer image for this iOS version could not be downloaded. Check the internet connection."
    return str(error) or name


class NoServiceWatch:
    """On a Mac there is no Apple Devices service to heal: usbmuxd is part of macOS."""
    healing = False

    def event(self, kind: str, **extra) -> None:
        pass

    async def observe(self, why: str) -> None:
        pass


class LocationEngine:
    def __init__(self, apple_watch=None) -> None:
        self.state = State()
        self._lock = asyncio.Lock()
        self._stack: contextlib.AsyncExitStack | None = None
        self._sim = None        # LocationSimulation channel
        self._info = None       # DeviceInfo channel
        self._proc = None       # ProcessControl channel
        self.listeners: list = []       # callables(state_dict), e.g. the tray
        if apple_watch is None and os.name == "nt":
            from .apple_service import AppleServiceWatch
            apple_watch = AppleServiceWatch()
        elif apple_watch is None:
            apple_watch = NoServiceWatch()   # a Mac's own usbmuxd needs no healing
        self.apple = apple_watch        # heals Apple's service when it loses the phone
        self.store = None               # DeviceStore: saved phones, the chosen one first
        self.online: list[str] = []     # ids of the phones seen now (Apple's service, and adb)
        self.android = droid.Android()
        self._android_waiting = False   # an Android phone on the cable waits for "Allow"

    # ---------- device discovery ----------
    def _chosen_android(self) -> bool:
        return bool(self.store) and self.store.platform(self.store.selected()) == "android"

    async def _android_phones(self) -> list[dict]:
        """Android phones online now; adb is asked only once an Android phone has been saved."""
        saved = self.store.androids() if self.store else []
        if not saved or not self.android.available():
            return []
        try:
            phones, self._android_waiting = await asyncio.to_thread(self.android.phones, saved)
        except Exception as error:  # noqa: BLE001
            log.info("adb listing failed: %s", error)
            phones, self._android_waiting = [], False
        return phones

    async def find_device(self) -> dict | None:
        phones = await self._android_phones()
        seen = {p["udid"] for p in phones}
        if self._chosen_android():
            try:
                from pymobiledevice3.usbmux import list_devices
                seen |= {d.serial for d in await list_devices()}      # only for the marks in the list
            except Exception:  # noqa: BLE001
                pass
            self.online = sorted(seen)
            chosen = self.store.selected()
            phone = next((p for p in phones if p["udid"] == chosen), None)
            if phone is None:
                self.state.why = "unauthorized" if self._android_waiting else "android_none"
                return None
            self.state.why = ""
            self.store.remember(phone)
            return phone
        info = await self._find_iphone()
        self.online = sorted(set(self.online) | seen)
        return info

    async def _find_iphone(self) -> dict | None:
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.usbmux import list_devices

        try:
            devices = await list_devices()
        except Exception as error:  # noqa: BLE001
            log.warning("usbmux unavailable: %s", error)
            self.online = []
            self.state.why = "service"
            return None
        if not devices:
            self.online = []
            self.state.why = "none"
            return None
        self.online = sorted({d.serial for d in devices})
        chosen = self.store.selected() if self.store else ""
        # The chosen phone first, then USB before Wi-Fi.
        devices.sort(key=lambda d: (0 if d.serial == chosen else 1,
                                    0 if str(d.connection_type).upper().startswith("USB") else 1))
        for dev in devices:
            info = {"udid": dev.serial, "connection": "USB" if str(dev.connection_type).upper().startswith("USB") else "WiFi"}
            try:
                lockdown = await create_using_usbmux(serial=dev.serial, autopair=False)
                info["name"] = lockdown.short_info.get("DeviceName") or "iPhone"
                info["ios"] = lockdown.short_info.get("ProductVersion") or ""
                with contextlib.suppress(Exception):
                    await lockdown.close()
            except Exception as error:  # noqa: BLE001
                info["name"], info["ios"] = "iPhone", ""
                log.info("lockdown info failed for %s: %s", dev.serial, error)
                self.state.why = "locked"
                return info
            self.state.why = ""
            if self.store:
                self.store.remember(info)
            return info
        self.state.why = "none"
        return None

    async def refresh_device(self) -> dict:
        if not self.state.connected:
            self.state.device = await self.find_device()
            if not self._chosen_android():
                await self.apple.observe(self.state.why)
            self._notify()
        return self.state.as_dict()

    # ---------- session (the tunnel + the three instruments channels) ----------
    async def _mount_image(self, udid: str) -> None:
        """Mount the Developer Disk Image (downloaded for this iOS version when missing)."""
        from pymobiledevice3.exceptions import AlreadyMountedError
        from pymobiledevice3.lockdown import create_using_usbmux
        from pymobiledevice3.services.mobile_image_mounter import auto_mount

        lockdown = await create_using_usbmux(serial=udid, autopair=False)
        try:
            if not await lockdown.get_developer_mode_status():
                from pymobiledevice3.exceptions import DeveloperModeIsNotEnabledError
                raise DeveloperModeIsNotEnabledError()
            with contextlib.suppress(AlreadyMountedError):
                await asyncio.wait_for(auto_mount(lockdown), 180)
                log.info("developer image mounted on %s", udid)
        finally:
            with contextlib.suppress(Exception):
                await lockdown.close()

    async def _channels(self, udid: str) -> contextlib.AsyncExitStack:
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
        from pymobiledevice3.services.dvt.instruments.device_info import DeviceInfo
        from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
        from pymobiledevice3.services.dvt.instruments.location_simulation import LocationSimulation
        from pymobiledevice3.services.dvt.instruments.process_control import ProcessControl

        stack = contextlib.AsyncExitStack()
        try:
            rsd = await stack.enter_async_context(UserspaceRsdTunnel(serial=udid))
            dvt = await stack.enter_async_context(DvtProvider(rsd))
            self._sim = await stack.enter_async_context(LocationSimulation(dvt))
            self._info = await stack.enter_async_context(DeviceInfo(dvt))
            self._proc = await stack.enter_async_context(ProcessControl(dvt))
        except BaseException:
            self._sim = self._info = self._proc = None
            with contextlib.suppress(Exception):
                await stack.aclose()
            raise
        return stack

    async def _open(self) -> None:
        if self._sim is not None:
            return
        device = await self.find_device()
        if device is None:
            raise RuntimeError("No iPhone found. " + WHY.get(self.state.why, WHY["none"]))
        if not supported(device.get("ios", "")):
            raise RuntimeError(f"iOS {device['ios']} is not supported. Locational Pro needs iOS 17.4 or later.")
        try:
            stack = await self._channels(device["udid"])
        except Exception as first:  # noqa: BLE001
            # The developer services are missing until the developer image is mounted (after every
            # restart of the phone): mount it, then open the channels once more.
            log.info("channels failed (%s: %s); mounting the developer image", first.__class__.__name__, first)
            await self._mount_image(device["udid"])
            stack = await self._channels(device["udid"])
        self._stack = stack
        self.state.device = device
        self.state.connected = True
        log.info("session open to %s (%s)", device.get("name"), device.get("connection"))

    async def _close(self) -> None:
        stack, self._stack = self._stack, None
        self._sim = self._info = self._proc = None
        self.state.connected = False
        if stack is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(stack.aclose(), 15)

    async def _locationd(self) -> int | None:
        return locationd_pid(await asyncio.wait_for(self._info.proclist(), 20))

    async def _hold(self) -> None:
        pid = await self._locationd()
        if pid is None:
            log.warning("locationd not found; hold skipped")
            return
        await asyncio.wait_for(self._proc.signal(pid, HOLD_SIGNAL), 15)
        log.info("hold: signal %d to locationd pid %d", HOLD_SIGNAL, pid)

    # ---------- Android: every step is one adb call, no session is kept open ----------
    async def _android_teleport(self, lat: float, lon: float) -> dict:
        async with self._lock:
            try:
                phone = await self.find_device()
                if phone is None:
                    raise RuntimeError("No Android phone found. " + droid.WHY.get(self.state.why, droid.WHY["android_none"]))
                if phone.get("sdk") and phone["sdk"] < droid.MIN_SDK:
                    raise RuntimeError(f"{phone['os']} is not supported. Locational Pro needs Android 12 or later.")
                await asyncio.to_thread(self.android.set_location, phone["transport"], lat, lon)
            except Exception as error:  # noqa: BLE001
                log.warning("android teleport failed: %s: %s", error.__class__.__name__, error)
                self.state.error = str(error) or error.__class__.__name__
                self._notify()
                raise RuntimeError(self.state.error) from error
            self.state.device = phone
            self.state.simulated = (lat, lon)
            self.state.error = ""
            self.state.changed_at = time.time()
            self._notify()
        return self.state.as_dict()

    async def _android_reset(self, udid: str) -> dict:
        async with self._lock:
            problem = ""
            if self.state.simulated is not None:
                try:
                    phone = next((p for p in await self._android_phones() if p["udid"] == udid), None)
                    if phone is None:
                        raise RuntimeError("the Android phone is not visible; it returns to its real location "
                                           "when it restarts")
                    await asyncio.to_thread(self.android.restore, phone["transport"])
                except Exception as error:  # noqa: BLE001
                    problem = str(error) or error.__class__.__name__
            self.state.simulated = None
            self.state.error = ("Part of the restore failed: " + problem) if problem else ""
            self.state.changed_at = time.time()
            self._notify()
        return self.state.as_dict()

    # ---------- public actions ----------
    async def teleport(self, lat: float, lon: float) -> dict:
        if self._chosen_android():
            return await self._android_teleport(lat, lon)
        async with self._lock:
            for attempt in (1, 2):
                try:
                    await self._open()
                    await asyncio.wait_for(self._sim.set(lat, lon), 20)
                    try:
                        await self._hold()
                    except Exception as error:  # noqa: BLE001
                        log.warning("hold failed: %s", error)
                    self.state.simulated = (lat, lon)
                    self.state.error = ""
                    self.state.changed_at = time.time()
                    break
                except Exception as error:  # noqa: BLE001
                    log.warning("teleport failed (attempt %d): %s: %s", attempt, error.__class__.__name__, error)
                    await self._close()
                    if attempt == 2 or error.__class__.__name__ == "DeveloperModeIsNotEnabledError":
                        self.state.error = explain(error)
                        self._notify()
                        raise RuntimeError(self.state.error) from error
            self._notify()
        return self.state.as_dict()

    async def reset(self) -> dict:
        """Stop the simulation, restart locationd, close everything."""
        moved = self.state.device or {}
        if moved.get("platform") == "android" or (not moved and self._chosen_android()):
            return await self._android_reset(moved.get("udid") or self.store.selected())
        async with self._lock:
            problems = []
            try:
                await self._open()      # reconnect if needed: the restore must reach the phone
                try:
                    await asyncio.wait_for(self._sim.clear(), 15)
                except Exception as error:  # noqa: BLE001
                    problems.append(f"stopLocationSimulation: {error}")
                try:
                    pid = await self._locationd()
                    if pid is not None:
                        await asyncio.wait_for(self._proc.kill(pid), 15)
                        log.info("restore: restarted locationd pid %d", pid)
                except Exception as error:  # noqa: BLE001
                    problems.append(f"locationd: {error}")
            except Exception as error:  # noqa: BLE001
                problems.append(explain(error))
            await self._close()
            self.state.simulated = None
            self.state.error = ("Part of the restore failed: " + "; ".join(problems)) if problems else ""
            self.state.changed_at = time.time()
            self._notify()
        return self.state.as_dict()

    def _notify(self) -> None:
        data = self.state.as_dict()
        for listener in list(self.listeners):
            with contextlib.suppress(Exception):
                listener(data)
