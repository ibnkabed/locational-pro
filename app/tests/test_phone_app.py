"""The Locational phone app for subscribers: checks that need no phone, no Apple Account and no service."""
from __future__ import annotations

import os
import plistlib
import sys
import tempfile
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("LPRO_DATA", tempfile.mkdtemp(prefix="lpro-test-"))

import pytest  # noqa: E402

from lpro import phone_app  # noqa: E402


class FakeLicense:
    def __init__(self, kind="license", entitled=True, key="KEY"):
        self.kind, self._entitled, self.key = kind, entitled, key
        self.cloud, self.machine = "https://x.test", "a" * 64

    def entitled(self):
        return self._entitled


def make_ipa(path: Path) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Payload/Locational.app/Info.plist", b"plist")
        z.writestr("Payload/Locational.app/Locational", b"binary")
        z.writestr("Payload/Locational.app/pairing.plist", b"old")
    return path


def test_pairing_goes_inside_the_app_bundle(tmp_path):
    ipa = make_ipa(tmp_path / "in.ipa")
    record = plistlib.dumps({"HostID": "h", "UDID": "u"})
    out = phone_app.with_pairing(ipa, record, tmp_path / "out.ipa")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert names.count("Payload/Locational.app/pairing.plist") == 1
        assert plistlib.loads(z.read("Payload/Locational.app/pairing.plist"))["UDID"] == "u"
        assert "Payload/Locational.app/Locational" in names


def test_not_an_iphone_app_is_refused(tmp_path):
    bad = tmp_path / "bad.ipa"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("hello.txt", b"x")
    with pytest.raises(ValueError):
        phone_app.with_pairing(bad, b"", tmp_path / "o.ipa")


@pytest.mark.parametrize("license", [FakeLicense(kind="trial"), FakeLicense(entitled=False)])
def test_only_an_active_subscription_installs(license):
    app = phone_app.PhoneApp(license)
    with pytest.raises(PermissionError):
        app.install_ios("UDID", "a@b.c", True)
    with pytest.raises(PermissionError):
        app.install_android("t", "UDID")


def test_fetch_without_a_key_asks_for_the_license():
    with pytest.raises(PermissionError):
        phone_app.fetch("https://x.test", "a" * 64, "", "ios")


def test_renewals_follow_the_subscription(monkeypatch):
    started = []
    app = phone_app.PhoneApp(FakeLicense())
    monkeypatch.setattr(app, "install_ios", lambda *a, **k: started.append(a))
    now = time.time()
    app.records = [{"udid": "A", "platform": "ios", "apple_id": "a@b.c", "saved": True, "expires_at": now + 86_400},
                   {"udid": "B", "platform": "ios", "apple_id": "a@b.c", "saved": True, "expires_at": now + 6 * 86_400}]
    assert not app.renew_due([])                 # the iPhone is not reachable
    assert app.renew_due(["A", "B"]) and started[-1][0] == "A"
    assert not app.renew_due(["A", "B"])         # tried within the hour
    app.license = FakeLicense(kind="trial")
    app.records[0]["last_try"] = 0
    assert not app.renew_due(["A"])              # no renewal once the subscription is gone


def test_the_first_pass_goes_inside_the_app_bundle(tmp_path):
    ipa = make_ipa(tmp_path / "in.ipa")
    out = phone_app.with_pairing(ipa, b"rec", tmp_path / "out.ipa", "BODY.SIG")
    with zipfile.ZipFile(out) as z:
        assert z.read("Payload/Locational.app/pass.txt") == b"BODY.SIG"


class FakeAdb:
    def __init__(self):
        self.calls = []

    def run(self, args, timeout=20, stdin=None):
        self.calls.append(args)
        return ""


def test_upkeep_removes_the_app_once_the_subscription_ends(monkeypatch):
    adb = FakeAdb()
    license = FakeLicense(entitled=False)
    license.status = "sub_inactive"
    app = phone_app.PhoneApp(license, adb)
    app.records = [{"udid": "AND", "platform": "android", "pass_at": 0}, {"udid": "OFF", "platform": "android"}]
    did = app.upkeep([], [{"udid": "AND", "transport": "t1"}])
    assert did == ["removed android"]
    assert adb.calls == [["-s", "t1", "uninstall", phone_app.PACKAGE]]
    assert [r["udid"] for r in app.records] == ["OFF"]       # the phone not connected keeps its record for later


def test_upkeep_keeps_the_app_while_offline_and_renews_its_pass(monkeypatch):
    adb = FakeAdb()
    license = FakeLicense(entitled=False)
    license.status = "offline"
    app = phone_app.PhoneApp(license, adb)
    app.records = [{"udid": "AND", "platform": "android", "pass_at": 0}]
    assert app.upkeep([], [{"udid": "AND", "transport": "t1"}]) == []
    assert adb.calls == []
    license._entitled, license.status = True, "licensed"
    monkeypatch.setattr(phone_app, "get_pass", lambda *a: "P.S")
    assert app.upkeep([], [{"udid": "AND", "transport": "t1"}]) == ["pass android"]
    assert adb.calls[0][-2:] == ["pass", "P.S"] and "broadcast" in adb.calls[0]
    assert app.upkeep([], [{"udid": "AND", "transport": "t1"}]) == []        # once a day
