"""Access tokens, the trial clock, the flyout's place, the engine's helpers and the API's guards."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["LPRO_DATA"] = tempfile.mkdtemp(prefix="lpro-test-")

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402

from lpro import engine as engine_mod  # noqa: E402
from lpro.flyout import place  # noqa: E402
from lpro.license import License, verify_token  # noqa: E402

PRIVATE = Ed25519PrivateKey.generate()
PUBLIC = base64.b64encode(PRIVATE.public_key().public_bytes(serialization.Encoding.Raw,
                                                           serialization.PublicFormat.Raw)).decode()


def b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def token(machine: str, kind: str, exp: float) -> str:
    body = b64u(json.dumps({"m": machine, "k": kind, "exp": exp}).encode())
    return body + "." + b64u(PRIVATE.sign(body.encode()))


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def make(replies: list, tmp_path, clock=None) -> tuple[License, list]:
    calls = []

    def post(url, payload, timeout=15):
        calls.append(payload)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
    lic = License(tmp_path / "license.json", cloud="https://x.test", public_key=PUBLIC, post=post,
                  machine="M1", clock=clock or Clock())
    return lic, calls


def ok(kind: str, now: float, exp: float, **extra) -> dict:
    return {"ok": True, "kind": kind, "token": token("M1", kind, exp), "now": now, "exp": exp, **extra}


def test_token_signature_is_checked():
    good = token("M1", "license", 50)
    assert verify_token(good, PUBLIC)["m"] == "M1"
    body, sig = good.split(".")
    forged = b64u(json.dumps({"m": "M1", "k": "license", "exp": 9e9}).encode()) + "." + sig
    with pytest.raises(ValueError):
        verify_token(forged, PUBLIC)


def test_trial_runs_on_the_services_clock_not_the_pcs(tmp_path):
    clock = Clock()
    lic, calls = make([ok("trial", now=5000, exp=5900, trial_end=8600)], tmp_path, clock)
    view = lic.check_now(phone="UDID", start_trial=True)
    assert view["entitled"] and view["kind"] == "trial" and view["remaining"] == 3600
    assert calls[0]["start_trial"] is True and calls[0]["phone"] and calls[0]["phone"] != "UDID"
    clock.t += 600
    assert lic.remaining() == 3000 and lic.entitled()
    clock.t += 301                      # the 15-minute token ran out and was not renewed
    assert not lic.entitled() and lic.view()["status"] == "offline"


def test_a_token_for_another_pc_is_refused(tmp_path):
    reply = {"ok": True, "kind": "license", "token": token("OTHER", "license", 900), "now": 0, "exp": 900}
    lic, _ = make([reply], tmp_path)
    assert not lic.check_now()["entitled"]


def test_refusal_ends_access_at_once_but_a_network_hiccup_does_not(tmp_path):
    lic, _ = make([ok("license", 0, 900), OSError("down"), {"ok": False, "reason": "sub_inactive"}], tmp_path)
    assert lic.check_now()["entitled"]
    assert lic.check_now()["entitled"]                     # offline: the held token still counts
    view = lic.check_now()
    assert not view["entitled"] and view["status"] == "sub_inactive"


def test_activation_saves_the_key_only_when_it_works(tmp_path):
    lic, calls = make([{"ok": False, "reason": "key_other_machine"}, {"ok": False, "reason": "trial_ready"}, ok("license", 0, 900)], tmp_path)
    assert lic.activate_now("AAAA-BBBB")["status"] == "key_other_machine"
    assert lic.key == "" and not (tmp_path / "license.json").exists()
    assert lic.activate_now(" CCCC-DDDD ")["status"] == "licensed"
    assert lic.key == "CCCC-DDDD" and calls[2]["key"] == "CCCC-DDDD" and calls[1]["key"] == ""
    assert json.loads((tmp_path / "license.json").read_text())["key"] == "CCCC-DDDD"
    with pytest.raises(ValueError):
        lic.activate_now("  ")


def test_place_sits_above_the_icon_and_inside_the_screen():
    area = (0, 0, 3840, 2040)                       # taskbar at the bottom
    assert place(area, (1200, 1920), (3500, 2060, 3548, 2108)) == (3840 - 1200 - 12, 2040 - 1920 - 12)
    assert place(area, (1200, 1920), (1000, 2060, 1048, 2108)) == (1024 - 600, 2040 - 1920 - 12)
    assert place(area, (1200, 1920), None) == (3840 - 1200 - 12, 2040 - 1920 - 12)
    assert place((0, 120, 3840, 2160), (1200, 1920), (20, 40, 68, 88)) == (12, 132)   # taskbar at the top, RTL


def test_engine_helpers():
    assert engine_mod.supported("17.4") and engine_mod.supported("26.7.2") and engine_mod.supported("")
    assert not engine_mod.supported("17.3.1") and not engine_mod.supported("16.7")
    procs = [{"name": "x", "pid": 1}, {"name": "locationd", "realAppName": "/usr/libexec/locationd", "pid": 77}]
    assert engine_mod.locationd_pid(procs) == 77 and engine_mod.locationd_pid([]) is None

    class DeveloperModeIsNotEnabledError(Exception):
        pass
    assert "Developer Mode" in engine_mod.explain(DeveloperModeIsNotEnabledError())


class FakeEngine:
    def __init__(self) -> None:
        self.state = engine_mod.State()
        self.online, self.store, self.listeners = [], None, []
        self.moves = []

    async def refresh_device(self):
        return self.state.as_dict()

    async def teleport(self, lat, lon):
        self.moves.append((lat, lon))
        self.state.simulated = (lat, lon)

    async def reset(self):
        self.state.simulated = None


class FakeLicense:
    def __init__(self, entitled: bool) -> None:
        self.ok = entitled

    def entitled(self):
        return self.ok

    def view(self):
        return {"status": "licensed" if self.ok else "trial_over", "entitled": self.ok, "message": "ended"}

    async def run(self, engine):
        await asyncio.sleep(3600)


def client(entitled: bool):
    from fastapi.testclient import TestClient
    from lpro.server import build_app
    eng = FakeEngine()
    return TestClient(build_app(eng, FakeLicense(entitled), secret="S3")), eng


def test_api_needs_the_window_secret():
    with client(True)[0] as c:
        assert c.get("/api/status").status_code == 403
        assert c.get("/api/status", headers={"x-lpro": "S3"}).status_code == 200
        assert "S3" in c.get("/").text


def test_moving_needs_access():
    c, eng = client(False)
    with c:
        r = c.post("/api/teleport", json={"lat": 1, "lon": 2}, headers={"x-lpro": "S3"})
        assert r.status_code == 402 and eng.moves == []
    c, eng = client(True)
    with c:
        r = c.post("/api/teleport", json={"lat": 48.8584, "lon": 2.2945, "name": "Eiffel Tower"}, headers={"x-lpro": "S3"})
        assert r.status_code == 200 and eng.moves == [(48.8584, 2.2945)] and r.json()["favorite"] == "Eiffel Tower"
        assert c.post("/api/teleport", json={"lat": 91, "lon": 0}, headers={"x-lpro": "S3"}).status_code == 400
        assert c.post("/api/open", json={"url": "file:///c:/x"}, headers={"x-lpro": "S3"}).status_code == 400


# ---------- Android ----------
from lpro import android as droid  # noqa: E402
from lpro.devices import DeviceStore  # noqa: E402

ADB_LIST = """* daemon started successfully
List of devices attached
R58M123ABC             device product:o1sxxx model:SM_G991B device:o1s transport_id:1
192.168.1.20:5555      device product:o1sxxx model:SM_G991B device:o1s transport_id:2
ZY22XXXX               unauthorized usb:1-2 transport_id:3
emulator-5554          offline
"""


def test_android_parsers():
    devs = droid.parse_devices(ADB_LIST)
    assert [d["transport"] for d in devs] == ["R58M123ABC", "192.168.1.20:5555", "ZY22XXXX", "emulator-5554"]
    assert devs[0]["model"] == "SM G991B" and devs[2]["state"] == "unauthorized"
    assert droid.is_network("192.168.1.20:5555") and not droid.is_network("R58M123ABC")
    assert droid.is_network("adb-R58M123ABC-x1y2._adb-tls-connect._tcp")
    props = droid.parse_props("R58M123ABC\nsamsung\nSM-G991B\n16\n36\n")
    assert props == {"serial": "R58M123ABC", "name": "Samsung SM-G991B", "release": "16", "sdk": 36}
    assert droid.parse_props("X\ngoogle\nPixel 9\n15\n35\n")["name"] == "Google Pixel 9"
    assert droid.parse_props("X\nPixel\nPixel 9\n15\n35\n")["name"] == "Pixel 9"
    assert droid.parse_ip("    inet 192.168.1.20/24 brd 192.168.1.255 scope global wlan0") == "192.168.1.20"
    assert droid.parse_ip("Device \"wlan0\" does not exist.") == ""


def test_android_scripts_and_confirmation():
    script = droid.set_script(48.8584, 2.2945)
    assert "appops set com.android.shell android:mock_location allow" in script
    assert "--location 48.8584000,2.2945000" in script and droid.HOLD_MARK in script
    assert "remove-test-provider" in droid.reset_script() and "mock_location default" in droid.reset_script()
    line = "      last location=Location[gps 48.858400,2.294500 hAcc=5.0 et=+44s41ms mock]"
    assert droid.confirms(line, 48.8584, 2.2945)
    assert not droid.confirms(line, 35.6586, 139.7454)
    assert not droid.confirms("      last location=Location[gps 48.858400,2.294500 hAcc=5.0 et=+44s]", 48.8584, 2.2945)
    assert not droid.confirms("", 1, 2)


class FakeAndroid:
    """Stands for adb: one Samsung on Wi-Fi."""

    def __init__(self) -> None:
        self.calls, self.visible = [], True

    def available(self):
        return True

    def phones(self, known=None):
        phone = {"udid": "R58M", "platform": "android", "name": "Samsung S21", "os": "Android 16", "sdk": 36,
                 "connection": "WiFi", "transport": "192.168.1.20:5555"}
        return ([phone] if self.visible else []), False

    def set_location(self, transport, lat, lon):
        self.calls.append(("set", transport, lat, lon))

    def restore(self, transport):
        self.calls.append(("restore", transport))


class QuietApple:
    healing = False

    async def observe(self, why):
        raise AssertionError("Apple's service is not watched while an Android phone is chosen")


def test_engine_hands_an_android_phone_to_adb(tmp_path):
    store = DeviceStore(tmp_path / "devices.json")
    store.remember({"udid": "R58M", "platform": "android", "name": "Samsung S21", "os": "Android 16", "ip": "192.168.1.20"})
    assert store.platform("R58M") == "android" and store.platform("nope") == "" and len(store.androids()) == 1
    eng = engine_mod.LocationEngine(apple_watch=QuietApple())
    eng.store, eng.android = store, FakeAndroid()

    async def scenario():
        state = await eng.refresh_device()
        assert state["device"]["name"] == "Samsung S21" and state["why"] == "" and "R58M" in eng.online
        state = await eng.teleport(48.8584, 2.2945)
        assert state["mode"] == "fixed" and eng.android.calls == [("set", "192.168.1.20:5555", 48.8584, 2.2945)]
        state = await eng.reset()
        assert state["mode"] == "real" and state["error"] == "" and eng.android.calls[-1] == ("restore", "192.168.1.20:5555")
        eng.android.visible = False
        state = await eng.refresh_device()
        assert state["device"] is None and state["why"] == "android_none" and "Android" in state["hint"]
        with pytest.raises(RuntimeError):
            await eng.teleport(1, 2)
    asyncio.run(scenario())


def test_adding_an_old_android_is_refused(tmp_path):
    store = DeviceStore(tmp_path / "devices.json")

    class Old(FakeAndroid):
        def ensure_tools(self):
            pass

        def phones(self, known=None):
            return [{"udid": "OLD", "platform": "android", "name": "Old", "os": "Android 11", "sdk": 30,
                     "connection": "USB", "transport": "OLD"}], False
    with pytest.raises(RuntimeError, match="Android 12"):
        asyncio.run(droid.add_by_cable(Old(), store, wait_s=5))
    assert store.load()["devices"] == []
