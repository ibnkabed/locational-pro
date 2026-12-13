"""Downloadal checks that need no iPhone and no Apple Account."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["DOWNLOADAL_DATA"] = tempfile.mkdtemp(prefix="dl-test-")
sys.path.insert(0, str(ROOT))

from dl import catalog, core, manager, paths, server  # noqa: E402

paths.ensure()


def test_catalog_has_no_locational_and_points_to_releases():
    keys = [a["key"] for a in catalog.APPS]
    assert "locational" not in keys and len(keys) == 5
    for app in catalog.APPS:
        assert app["file"].endswith("-unsigned.ipa")
        assert catalog.url(app, app["file"]).startswith(f"https://github.com/{app['repo']}/releases/latest/download/")
        assert (ROOT / "static" / "apps" / f"{app['key']}.png").exists()


def test_engine_answers():
    assert core.run_simple(["version"]).get("event") == "version"
    assert isinstance(core.devices(), list)


def test_renewals_are_due_before_seven_days_end():
    m = manager.Manager()
    now = time.time()
    m.installed = [
        {"app": "sihha", "udid": "A", "apple_id": "x@y.z", "saved": True, "expires_at": now + 6 * manager.DAY},
        {"app": "gradal", "udid": "A", "apple_id": "x@y.z", "saved": True, "expires_at": now + 1 * manager.DAY},
        {"app": "revisal", "udid": "A", "apple_id": "x@y.z", "saved": False, "expires_at": now + 1 * manager.DAY},
        {"app": "wifi-talk", "udid": "A", "apple_id": "x@y.z", "saved": True, "expires_at": now,
         "attention": "needs-sign-in"},
    ]
    assert [r["app"] for r in m.due(now)] == ["gradal"]
    assert m.attention()


def test_api_needs_the_window_secret():
    from fastapi.testclient import TestClient

    client = TestClient(server.build_app(manager.Manager(), secret="s3"))
    assert client.get("/api/state").status_code == 403
    state = client.get("/api/state", headers={"x-dl": "s3"}).json()
    assert state["limit"] == 3 and len(state["apps"]) == 5
    page = client.get("/").text
    assert 'content="s3"' in page and "{{" not in page
    bad = client.post("/api/install", headers={"x-dl": "s3"}, json={"app": "sihha", "udid": "A", "apple_id": "nope"})
    assert bad.status_code == 400 and bad.json()["error"] == "apple-id"


def test_answers_only_pass_known_fields():
    sent = []

    class FakeManager(manager.Manager):
        def answer(self, payload):
            sent.append(payload)

    from fastapi.testclient import TestClient

    client = TestClient(server.build_app(FakeManager(), secret="k"))
    client.post("/api/answer", headers={"x-dl": "k"}, json={"code": "123456", "evil": "x"})
    assert sent == [{"code": "123456"}]


def test_settings_never_hold_a_password():
    m = manager.Manager()
    m.save_settings(apple_id="a@b.c", remember=True, password="secret")
    saved = json.loads(manager.SETTINGS.read_text(encoding="utf-8"))
    assert "password" not in saved and saved["apple_id"] == "a@b.c"
