"""The apps Downloadal installs: each one's latest release on GitHub, checked against its published SHA-256."""
from __future__ import annotations

import hashlib
import logging
import urllib.request
from pathlib import Path

from .paths import CACHE, VERSION

log = logging.getLogger("dl.catalog")

# key, names, the public repository and the file its releases carry. Locational is not here: it is part of
# Locational Pro, which installs it for its subscribers.
APPS: list[dict] = [
    {"key": "cinema-taste", "name": "Cinema Taste", "name_ar": "الذائقة السينمائية", "repo": "ibnkabed/cinema-taste-app",
     "file": "CinemaTaste-unsigned.ipa",
     "about": "Your film and series journal, scored by your taste.", "about_ar": "دفتر أفلامك ومسلسلاتك، مرتّب حسب ذائقتك."},
    {"key": "sihha", "name": "Sihha", "name_ar": "صحة", "repo": "ibnkabed/sihha-app", "file": "Sihha-unsigned.ipa",
     "about": "Lab results, medicines and watch data in one place.", "about_ar": "نتائج التحاليل والأدوية وبيانات الساعة في مكان واحد."},
    {"key": "wifi-talk", "name": "WiFi Talk", "name_ar": "WiFi Talk", "repo": "ibnkabed/wifi-talk-app",
     "file": "WiFiTalk-unsigned.ipa",
     "about": "Your iPhone as your PC's keyboard, trackpad, microphone and speaker.",
     "about_ar": "جوالك لوحة مفاتيح الكمبيوتر وفأرته وميكروفونه وسماعته."},
    {"key": "gradal", "name": "Gradal", "name_ar": "Gradal", "repo": "ibnkabed/gradal-app", "file": "Gradal-unsigned.ipa",
     "about": "Exams, answer sheets and grading for teachers.", "about_ar": "اختبارات وأوراق إجابة وتصحيح للمعلمين."},
    {"key": "revisal", "name": "Revisal", "name_ar": "Revisal", "repo": "ibnkabed/revisal-app", "file": "Revisal-unsigned.ipa",
     "about": "Review lessons, Tahsili and Qudurat with questions.", "about_ar": "مراجعة المنهج والتحصيلي والقدرات بالأسئلة."},
]
BY_KEY = {a["key"]: a for a in APPS}
UA = f"Downloadal/{VERSION}"


def url(app: dict, name: str) -> str:
    return f"https://github.com/{app['repo']}/releases/latest/download/{name}"


def _get(address: str, limit: int) -> bytes:
    request = urllib.request.Request(address, headers={"User-Agent": UA})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file too large")
    return data


def expected_sha256(app: dict) -> str:
    text = _get(url(app, app["file"] + ".sha256"), 4096).decode("utf-8", "replace").strip()
    digest = text.split()[0].lower() if text else ""
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise ValueError("the release has no valid SHA-256")
    return digest


def fetch(app: dict, progress=None) -> Path:
    """The app's latest IPA in the cache, downloaded only when the release changed. Verified every time."""
    digest = expected_sha256(app)
    target = CACHE / f"{app['key']}-{digest[:12]}.ipa"
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return target
    request = urllib.request.Request(url(app, app["file"]), headers={"User-Agent": UA})
    sha, size, done = hashlib.sha256(), 0, 0
    tmp = target.with_suffix(".part")
    with urllib.request.urlopen(request, timeout=60) as response, open(tmp, "wb") as out:
        size = int(response.headers.get("Content-Length") or 0)
        while chunk := response.read(1 << 20):
            out.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if progress and size:
                progress(done / size)
    if sha.hexdigest() != digest:
        tmp.unlink(missing_ok=True)
        raise ValueError("the downloaded app does not match its published SHA-256")
    for old in CACHE.glob(f"{app['key']}-*.ipa"):
        old.unlink(missing_ok=True)
    tmp.replace(target)
    return target
