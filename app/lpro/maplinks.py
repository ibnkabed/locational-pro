"""Google Maps links pasted in the search box, e.g. https://maps.app.goo.gl/<id> shared from a phone.

The short link redirects to a maps URL that usually holds only the place's name and address, not its
coordinates, so the maps page itself is read: its preview map is centered on the place
(`center=<lat>%2C<lon>`). Coordinates already in a URL (`!3d..!4d..`, `@lat,lon`, `q=lat,lon`, `ll=`) are
used without fetching anything. Only Google Maps hosts are fetched.
"""
from __future__ import annotations

import re
import urllib.parse
import urllib.request

HOSTS = ("maps.app.goo.gl", "goo.gl", "maps.google.com", "www.google.com", "google.com")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
NUM = r"(-?\d{1,3}\.\d+)"
PATTERNS = (
    re.compile(r"!3d" + NUM + r"!4d" + NUM),
    re.compile(r"@" + NUM + "," + NUM),
    re.compile(r"[?&](?:q|ll|query|center|destination)=" + NUM + r"(?:,|%2C)\+?" + NUM, re.I),
    re.compile(r"center=" + NUM + r"%2C" + NUM),
)


def is_maps_link(text: str) -> bool:
    try:
        u = urllib.parse.urlparse(text.strip())
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or host not in HOSTS:
        return False
    return host.endswith("goo.gl") or host == "maps.google.com" or u.path.startswith("/maps")


def coords_in(text: str) -> tuple[float, float] | None:
    for p in PATTERNS:
        m = p.search(text)
        if m:
            lat, lon = float(m.group(1)), float(m.group(2))
            if -90 <= lat <= 90 and -180 <= lon <= 180 and (lat, lon) != (0.0, 0.0):
                return lat, lon
    return None


def name_in(url: str) -> str:
    """The place name from `q=` (its first part before the address), or from `/place/<name>/`."""
    u = urllib.parse.urlparse(url)
    q = urllib.parse.parse_qs(u.query).get("q", [""])[0]
    if q and not coords_in("?q=" + urllib.parse.quote(q, safe=",")):
        return q.split(",")[0].strip()[:60]
    m = re.search(r"/place/([^/]+)", u.path)
    return urllib.parse.unquote_plus(m.group(1)).split(",")[0].strip()[:60] if m else ""


def _get(url: str, timeout: float = 10) -> tuple[str, str]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=timeout) as r:      # follows the redirects
        final = r.geturl()
        if not is_maps_link(final):
            raise ValueError("The link did not lead to Google Maps")
        return final, r.read(600_000).decode("utf-8", "replace")


def resolve(link: str) -> dict:
    link = link.strip()
    if not is_maps_link(link):
        raise ValueError("Not a Google Maps link")
    found = coords_in(link)
    if found:
        return {"lat": found[0], "lon": found[1], "name": name_in(link)}
    final, page = _get(link)
    found = coords_in(final) or coords_in(page)
    if not found:
        raise ValueError("No coordinates were found in the link")
    return {"lat": found[0], "lon": found[1], "name": name_in(final)}
