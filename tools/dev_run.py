"""Development run: the app from source, with its own data folder and tray identity, so it never
mixes with an installed copy. LPRO_DEV_MACHINE replaces the PC id (to keep the real PC's trial untouched)."""
import os
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
sys.path.insert(0, str(APP))
os.environ.setdefault("LPRO_DATA", str(Path(tempfile.gettempdir()) / "LocationalPro-dev"))
os.environ.setdefault("LPRO_TRAY_GUID", "0f2b6f0e-3c1d-4b7a-9d55-7a1e2c3d4e5f")

import lpro.license as license_module  # noqa: E402

if os.environ.get("LPRO_DEV_MACHINE"):
    license_module.machine_id = lambda: os.environ["LPRO_DEV_MACHINE"]

import main  # noqa: E402

sys.exit(main.main(sys.argv))
