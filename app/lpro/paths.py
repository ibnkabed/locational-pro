"""Where Locational Pro keeps its files.

Program files (page, icons) sit beside the code, or inside the bundle when frozen.
User data (saved phones, favorites, the license key, logs) lives in %LOCALAPPDATA%\\Locational Pro.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Locational Pro"
VERSION = "1.1.0"

if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
else:
    ROOT = Path(__file__).resolve().parents[1]

DATA = Path(os.environ.get("LPRO_DATA") or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME))
LOGS = DATA / "logs"
STATIC = ROOT / "static"
ASSETS = ROOT / "assets"


def ensure() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)
