"""The local server behind the window: the page and its JSON API, on 127.0.0.1 only.

Every API call carries the session secret the page was given, so no other page on this PC can start an install
or read the window's questions.
"""
from __future__ import annotations

import ctypes
import os
import secrets

from .paths import STATIC, VERSION


def ui_language() -> str:
    """Arabic when Windows speaks Arabic, English otherwise (DOWNLOADAL_LANG overrides, for checks)."""
    forced = os.environ.get("DOWNLOADAL_LANG")
    if forced in ("ar", "en"):
        return forced
    try:
        return "ar" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x01 else "en"
    except Exception:  # noqa: BLE001
        return "en"


def build_app(manager, window=None, secret: str | None = None, autostart=None):
    from fastapi import Body, FastAPI, Request
    from fastapi.responses import HTMLResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles

    secret = secret or secrets.token_urlsafe(24)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    lang = ui_language()

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path.startswith("/api/") and not secrets.compare_digest(request.headers.get("x-dl", ""), secret):
            return JSONResponse({"error": "forbidden"}, 403)
        return await call_next(request)

    def view(**extra) -> dict:
        return {**manager.state(), "lang": lang, "version": VERSION, **extra}

    @app.get("/api/state")
    def state():
        return view()

    @app.post("/api/devices")
    def devices():
        manager.refresh_devices()
        return view()

    @app.post("/api/install")
    def install(body: dict = Body(...)):
        apple_id = str(body.get("apple_id") or "").strip()
        if "@" not in apple_id:
            return JSONResponse(view(error="apple-id"), 400)
        error = manager.install(str(body.get("app")), str(body.get("udid")), apple_id, bool(body.get("remember", True)))
        return JSONResponse(view(error=error), 409 if error else 200)

    @app.post("/api/answer")
    def answer(body: dict = Body(...)):
        allowed = {k: body[k] for k in ("password", "code", "sms", "devices", "resend", "abort") if k in body}
        manager.answer(allowed)
        return view()

    @app.post("/api/cancel")
    def cancel():
        manager.cancel()
        return view()

    @app.post("/api/renew")
    def renew():
        manager.renew_now()
        return view()

    @app.post("/api/forget")
    def forget(body: dict = Body(...)):
        manager.forget_app(str(body.get("app")), str(body.get("udid")))
        return view()

    @app.post("/api/sign-out")
    def sign_out():
        manager.sign_out()
        return view()

    @app.post("/api/settings")
    def settings(body: dict = Body(...)):
        if "autostart" in body:
            manager.save_settings(autostart=bool(body["autostart"]))
            if autostart:
                autostart(bool(body["autostart"]))
        return view()

    @app.post("/api/window/show")
    def show():
        if window:
            window.show()
        return {"ok": True}

    @app.post("/api/window/hide")
    def hide():
        if window:
            window.hide()
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    def index():
        page = (STATIC / "index.html").read_text(encoding="utf-8")
        return page.replace("{{SECRET}}", secret).replace("{{LANG}}", lang).replace("{{DIR}}", "rtl" if lang == "ar" else "ltr")

    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")
    return app
