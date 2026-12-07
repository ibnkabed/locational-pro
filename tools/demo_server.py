"""The window's page with a pretend iPhone and a pretend Android phone, for screenshots and the demo video. No real phone is
touched and the Locational Pro service is not called.   python tools/demo_server.py [port]

POST /demo/access {"mode": "trial"|"licensed"|"trial_over", "remaining": 3600} switches the access state.
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))
os.environ["LPRO_DATA"] = tempfile.mkdtemp(prefix="lpro-demo-")

import uvicorn  # noqa: E402
from fastapi import Body  # noqa: E402

from lpro import engine as engine_mod  # noqa: E402
from lpro.server import build_app  # noqa: E402

DEVICE = {"udid": "DEMO-0001", "name": "iPhone 17 Pro", "ios": "26.2", "connection": "WiFi"}
ANDROID = {"udid": "DEMO-0002", "platform": "android", "name": "Pixel 10 Pro", "os": "Android 16", "connection": "WiFi",
           "ip": "192.168.1.20"}


class DemoEngine:
    def __init__(self) -> None:
        self.state = engine_mod.State(device=dict(DEVICE))
        self.online, self.store, self.listeners = [DEVICE["udid"], ANDROID["udid"]], None, []

    async def refresh_device(self):
        if self.store:
            self.store.remember(DEVICE)
            self.store.remember(ANDROID)
            self.state.device = dict(ANDROID if self.store.selected() == ANDROID["udid"] else DEVICE)
        return self.state.as_dict()

    async def teleport(self, lat, lon):
        await asyncio.sleep(0.5)
        self.state.simulated, self.state.connected = (lat, lon), True

    async def reset(self):
        await asyncio.sleep(0.4)
        self.state.simulated, self.state.connected = None, False


class DemoLicense:
    def __init__(self) -> None:
        self.mode, self.left = "trial", 3600

    def entitled(self):
        return self.mode in ("trial", "licensed")

    def view(self):
        messages = {"trial": "Free trial running.", "licensed": "License active.",
                    "trial_over": "The free trial has ended. Subscribe to keep using Locational Pro."}
        return {"status": self.mode, "entitled": self.entitled(), "kind": {"trial": "trial", "licensed": "license"}.get(self.mode, ""),
                "remaining": self.left if self.mode == "trial" else 0, "message": messages[self.mode],
                "buy_url": "https://example.com/", "has_key": self.mode == "licensed", "key_hint": "…7F2A", "version": "1.0.0"}

    def activate_now(self, key, phone=""):
        self.mode = "licensed"
        return self.view()

    def check_now(self, phone="", start_trial=False):
        return self.view()

    async def run(self, engine):
        while True:
            await asyncio.sleep(1)
            if self.mode == "trial" and self.left > 0:
                self.left -= 1


license = DemoLicense()
app = build_app(DemoEngine(), license, secret="demo")


@app.post("/demo/access")
async def demo_access(body: dict = Body(...)):
    license.mode = body.get("mode", license.mode)
    license.left = int(body.get("remaining", license.left))
    return license.view()


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]) if len(sys.argv) > 1 else 47999, log_level="warning")
