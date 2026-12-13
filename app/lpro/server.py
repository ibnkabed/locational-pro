"""The local server behind the window: the page and its JSON API, on 127.0.0.1 only.

Every API call carries the session secret the window was given, so no other page on this PC can
drive the phone. Moving the phone needs a running trial or an active license.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import secrets
import time
from contextlib import asynccontextmanager

from . import android as droid
from . import maplinks
from .phone_app import PhoneApp
from .devices import DeviceStore, add_by_cable
from .paths import APP_NAME, DATA, STATIC

log = logging.getLogger("lpro.server")

FAVORITES = DATA / "favorites.json"
DEVICES = DATA / "devices.json"
PROBE_S = 5       # how often the phone is looked for while no session is open
RENEW_CHECK_S = 20 * 60   # how often the iPhone app's 7 days are checked
NEAR_M = 50       # a used place this close to a favorite is that favorite


def _read_favorites() -> list[dict]:
    try:
        items = json.loads(FAVORITES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if items and not any(f.get("pinned") for f in items):
        items[0]["pinned"] = True
    return items


def _near(f: dict, lat: float, lon: float) -> bool:
    try:
        dy = (float(f["lat"]) - lat) * 111_320
        dx = (float(f["lon"]) - lon) * 111_320 * math.cos(math.radians(lat))
    except (KeyError, TypeError, ValueError):
        return False
    return math.hypot(dx, dy) <= NEAR_M


def _write_favorites(items: list[dict]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = FAVORITES.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(FAVORITES)


def build_app(engine, license, window=None, secret: str | None = None, on_ready=None):
    """`window` offers show()/hide()/quit(); `license` is the access keeper (lpro.license.License)."""
    from fastapi import Body, FastAPI, HTTPException, Request
    from fastapi.responses import HTMLResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles

    secret = secret or secrets.token_urlsafe(24)

    @asynccontextmanager
    async def lifespan(app):
        if on_ready:
            on_ready(asyncio.get_running_loop())
        tasks = [asyncio.create_task(probe()), asyncio.create_task(license.run(engine)),
                 asyncio.create_task(renewals())]
        yield
        for task in tasks:
            task.cancel()
        # Whatever stops the server, the phone goes back to its real location.
        try:
            if engine.state.simulated is not None:
                await asyncio.wait_for(engine.reset(), 20)
        except Exception as error:  # noqa: BLE001
            log.warning("restore on shutdown failed: %s", error)
        if getattr(engine, "android", None) is not None:
            await asyncio.to_thread(engine.android.stop)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.secret = secret
    last_probe = {"t": 0.0}
    store = DeviceStore(DEVICES)
    engine.store = store
    adding = {"busy": False, "task": None}
    phone_app = PhoneApp(license, getattr(engine, "android", None))
    app.state.phone_app = phone_app

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path.startswith("/api/") and not secrets.compare_digest(
                request.headers.get("x-lpro", ""), secret):
            return JSONResponse({"error": "forbidden"}, 403)
        return await call_next(request)

    def view() -> dict:
        state = engine.state.as_dict()
        data = store.load()
        state["devices"] = [{**d, "online": d["udid"] in engine.online, "selected": d["udid"] == data.get("selected")}
                            for d in data["devices"]]
        state["adding"] = adding["busy"]
        state["healing"] = bool(getattr(getattr(engine, "apple", None), "healing", False))
        state["access"] = license.view()
        return state

    async def guarded(coro):
        try:
            await coro
            return view()
        except ValueError as error:
            raise HTTPException(400, str(error))
        except Exception as error:  # noqa: BLE001
            log.exception("action failed")
            return JSONResponse({**view(), "error": str(error) or error.__class__.__name__}, 502)

    async def probe():
        # The phone is looked for every PROBE_S whether the window is open or not, so the tray icon
        # always shows it.
        while True:
            if not engine.state.connected and time.time() - last_probe["t"] >= PROBE_S:
                last_probe["t"] = time.time()
                try:
                    await engine.refresh_device()
                except Exception as error:  # noqa: BLE001
                    log.warning("phone probe failed: %s", error)
            await asyncio.sleep(1)

    async def renewals():
        # The iPhone app lasts 7 days from its install; it is renewed here while the license runs.
        while True:
            await asyncio.sleep(RENEW_CHECK_S)
            try:
                phone_app.renew_due(list(engine.online))
                androids = await engine._android_phones()
                did = await asyncio.to_thread(phone_app.upkeep, list(engine.online), androids)
                if did:
                    log.info("phone app upkeep: %s", ", ".join(did))
            except Exception as error:  # noqa: BLE001
                log.warning("phone app renewal: %s", error)

    @app.get("/api/phone-app")
    async def phone_app_state():
        return phone_app.view()

    @app.post("/api/phone-app/install")
    async def phone_app_install(body: dict = Body(...)):
        udid = store.selected()
        if not udid:
            return JSONResponse({**phone_app.view(), "error": "Add the phone first (the phone+ button)."}, 400)
        try:
            if store.platform(udid) == "android":
                phone = await engine.find_device()
                if not phone or not phone.get("transport"):
                    raise RuntimeError("The Android phone is not reachable. Connect it and try again.")
                phone_app.install_android(phone["transport"], udid)
            else:
                apple_id = str(body.get("apple_id") or "").strip()
                if "@" not in apple_id:
                    raise ValueError("Type the email of your Apple Account.")
                phone_app.install_ios(udid, apple_id, bool(body.get("remember", True)))
        except PermissionError as error:
            return JSONResponse({**phone_app.view(), "error": str(error)}, 402)
        except (RuntimeError, ValueError) as error:
            return JSONResponse({**phone_app.view(), "error": str(error)}, 409)
        return phone_app.view()

    @app.post("/api/phone-app/answer")
    async def phone_app_answer(body: dict = Body(...)):
        phone_app.answer({k: body[k] for k in ("password", "code", "sms", "devices", "resend") if k in body})
        return phone_app.view()

    @app.post("/api/phone-app/cancel")
    async def phone_app_cancel():
        phone_app.cancel()
        return phone_app.view()

    @app.post("/api/phone-app/clear")
    async def phone_app_clear():
        phone_app.clear()
        return phone_app.view()

    @app.get("/api/status")
    async def status():
        return view()

    @app.post("/api/find")
    async def find():
        last_probe["t"] = time.time()
        await engine.refresh_device()
        return view()

    @app.post("/api/teleport")
    async def teleport(body: dict = Body(...)):
        if not license.entitled():
            return JSONResponse({**view(), "error": license.view()["message"] or "No active access."}, 402)
        lat, lon = float(body["lat"]), float(body["lon"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise HTTPException(400, "Coordinates out of range")
        result = await guarded(engine.teleport(lat, lon))
        if isinstance(result, dict):
            result["favorite"] = remember_place(str(body.get("name", "")), lat, lon)
        return result

    @app.post("/api/maplink")
    async def maplink(body: dict = Body(...)):
        try:
            return await asyncio.to_thread(maplinks.resolve, str(body.get("url", "")))
        except ValueError as error:
            raise HTTPException(400, str(error))
        except Exception as error:  # noqa: BLE001
            log.warning("map link failed: %s", error)
            raise HTTPException(502, "The link could not be opened: " + (str(error) or error.__class__.__name__))

    @app.post("/api/reset")
    async def reset():
        return await guarded(engine.reset())

    # ---------- access ----------
    def _phone() -> str:
        state = engine.state
        return (state.device or {}).get("udid", "") if (state.device and not state.why) else ""

    @app.post("/api/access/activate")
    async def activate(body: dict = Body(...)):
        try:
            result = await asyncio.to_thread(license.activate_now, str(body.get("key", "")), _phone())
        except ValueError as error:
            raise HTTPException(400, str(error))
        return {**view(), "access": result}

    @app.post("/api/access/refresh")
    async def refresh_access():
        await asyncio.to_thread(license.check_now, _phone(), False)
        return view()

    # ---------- the window ----------
    @app.post("/api/window/show")
    async def show_window():
        if window:
            window.show()
        return {"ok": True}

    @app.post("/api/window/hide")
    async def hide_window():
        if window:
            window.hide()
        return {"ok": True}

    @app.post("/api/open")
    async def open_link(body: dict = Body(...)):
        # Links leave the flyout for the default browser; only web links.
        url = str(body.get("url", ""))
        if not url.startswith("https://"):
            raise HTTPException(400, "Only https links can be opened")
        import webbrowser
        await asyncio.to_thread(webbrowser.open, url)
        return {"ok": True}

    # ---------- saved phones ----------
    @app.post("/api/devices/select")
    async def select_device(body: dict = Body(...)):
        udid = str(body.get("udid", ""))
        try:
            store.select(udid)
        except ValueError as error:
            raise HTTPException(400, str(error))
        if engine.state.device and engine.state.device.get("udid") != udid and (engine.state.connected or engine.state.simulated):
            await engine.reset()            # leave the other phone at its real location
        last_probe["t"] = time.time()
        await engine.refresh_device()
        return view()

    @app.post("/api/devices/add")
    async def add_device(body: dict = Body(default={})):
        if adding["busy"]:
            raise HTTPException(409, "A phone is already being added")
        android = str(body.get("platform", "")) == "android"
        adding["busy"] = True
        waiter = droid.add_by_cable(engine.android, store) if android else add_by_cable(store)
        task = adding["task"] = asyncio.get_running_loop().create_task(waiter)
        info, error = None, None
        try:
            info = await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.cancelled():
                task.cancel()               # the window went away: stop waiting with it
                adding["busy"], adding["task"] = False, None
                raise
        except Exception as problem:  # noqa: BLE001
            error = str(problem)
        adding["busy"], adding["task"] = False, None
        if error:
            return JSONResponse({**view(), "error": error}, 502)
        if info is None:
            return {**view(), "cancelled": True}
        last_probe["t"] = time.time()
        await engine.refresh_device()
        return {**view(), "added": info.get("name") or "phone", "developer_mode": info.get("developer_mode", True),
                "platform": "android" if android else "ios", "wifi": bool(info.get("ip"))}

    @app.post("/api/devices/add/cancel")
    async def cancel_add():
        task = adding["task"]
        if task is not None and not task.done():
            task.cancel()
        return view()

    @app.delete("/api/devices/{udid}")
    async def forget_device(udid: str):
        store.forget(udid)
        return view()

    # ---------- favorites ----------
    def remember_place(name: str, lat: float, lon: float) -> str:
        items = _read_favorites()
        for f in items:
            if _near(f, lat, lon):
                return f["name"]
        name = name.strip()[:60] or f"{lat:.5f}, {lon:.5f}"
        names = {f.get("name") for f in items}
        base, n = name, 2
        while name in names:
            name, n = f"{base} {n}", n + 1
        items.append({"name": name, "lat": lat, "lon": lon, "pinned": not items, "auto": True})
        _write_favorites(items)
        return name

    @app.get("/api/favorites")
    async def favorites():
        return _read_favorites()

    @app.post("/api/favorites/pin")
    async def pin_favorite(body: dict = Body(...)):
        name = str(body.get("name", ""))
        items = _read_favorites()
        if not any(f.get("name") == name for f in items):
            raise HTTPException(404, "Place not found")
        for f in items:
            f["pinned"] = f.get("name") == name
        _write_favorites(items)
        return items

    @app.post("/api/favorites/rename")
    async def rename_favorite(body: dict = Body(...)):
        old = str(body.get("old", ""))
        new = str(body.get("new", "")).strip()[:60]
        if not new:
            raise HTTPException(400, "The name is empty")
        items = _read_favorites()
        if any(f.get("name") == new for f in items if f.get("name") != old):
            raise HTTPException(400, "A saved place already has this name")
        for f in items:
            if f.get("name") == old:
                f["name"] = new
        _write_favorites(items)
        return items

    @app.post("/api/favorites/delete")
    async def delete_favorite(body: dict = Body(...)):
        name = str(body.get("name", ""))
        items = [f for f in _read_favorites() if f.get("name") != name]
        if items and not any(f.get("pinned") for f in items):
            items[0]["pinned"] = True       # the main view always has a place
        _write_favorites(items)
        return items

    @app.get("/")
    async def index():
        page = (STATIC / "index.html").read_text(encoding="utf-8").replace("{{SECRET}}", secret)
        return HTMLResponse(page, headers={"Cache-Control": "no-store"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.title = APP_NAME
    return app
