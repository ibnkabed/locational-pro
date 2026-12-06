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
