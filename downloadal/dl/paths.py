"""Where Downloadal keeps its files.

Program files (page, icons, the signing engine dlcore.exe) sit beside the code, or inside the bundle when frozen.
User data (the list of installed apps, the downloaded apps, logs) lives in %LOCALAPPDATA%\\Downloadal.
The Apple Account password is never written here: with "remember" it goes to Windows Credential Manager.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Downloadal"
VERSION = "1.0.0"
APP_ID = "IbnKabed.Downloadal"
SERVICE = "Downloadal"          # the name dlcore keeps its sign-in data under, in Windows Credential Manager

if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
else:
    ROOT = Path(__file__).resolve().parents[1]

DATA = Path(os.environ.get("DOWNLOADAL_DATA") or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / APP_NAME))
LOGS = DATA / "logs"
CACHE = DATA / "apps"
STATIC = ROOT / "static"
ASSETS = ROOT / "assets"


def core_exe() -> Path:
    """The signing engine: bundled in bin/, or the developer build of ../core."""
    for candidate in (ROOT / "bin" / "dlcore.exe",
                      ROOT.parent / "core" / "target" / "release" / "dlcore.exe"):
        if candidate.exists():
            return candidate
    return ROOT / "bin" / "dlcore.exe"


def ensure() -> None:
    for folder in (DATA, LOGS, CACHE):
        folder.mkdir(parents=True, exist_ok=True)
