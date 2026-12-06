"""Shows the running development copy's window and saves a screenshot of the screen: dev_shot.py <out.png> [wait_s]"""
import json
import os
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from PIL import ImageGrab

data = Path(os.environ.get("LPRO_DATA") or Path(tempfile.gettempdir()) / "LocationalPro-dev")
session = json.loads((data / "session.json").read_text())


def call(path, body=None):
    request = urllib.request.Request(f"http://127.0.0.1:{session['port']}{path}", data=json.dumps(body or {}).encode() if body is not None else None,
                                     method="POST" if body is not None else "GET",
                                     headers={"x-lpro": session["secret"], "Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(request, timeout=60).read())


if __name__ == "__main__":
    call("/api/window/show", {})
    time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 2.5)
    ImageGrab.grab().save(sys.argv[1])
    status = call("/api/status")
    print(json.dumps({k: status[k] for k in ("device", "why", "simulated", "access")}, indent=1))
