"""Builds Locational Pro for Mac on a macOS runner (.github/workflows/mac.yml): no Mac is needed here.

    python mac/build.py   ->  mac/dist/Locational Pro.app and mac/dist/LocationalPro-Mac.dmg

The app is signed ad hoc only (no Apple Developer Program, owner 2026-12-20): the first open needs
System Settings › Privacy & Security › «Open Anyway».
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

MAC = Path(__file__).resolve().parent
REPO = MAC.parent
APP = REPO / "app"
DIST, WORK = MAC / "dist", MAC / "build"
NAME = "Locational Pro"
BUNDLE = DIST / f"{NAME}.app"
DMG = DIST / "LocationalPro-Mac.dmg"


def version() -> str:
    sys.path.insert(0, str(APP))
    from lpro.paths import VERSION
    return VERSION


def build_app() -> None:
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", NAME,
        "--icon", str(APP / "assets" / "app-1024.png"), "--osx-bundle-identifier", "io.github.ibnkabed.locationalpro",
        "--paths", str(APP), "--add-data", f"{APP / 'static'}:static", "--add-data", f"{APP / 'assets'}:assets",
        "--collect-all", "pymobiledevice3", "--collect-all", "pytun_pmd3", "--recursive-copy-metadata", "pymobiledevice3",
        "--collect-submodules", "uvicorn", "--collect-submodules", "webview",
        "--exclude-module", "pytest", "--exclude-module", "IPython", "--exclude-module", "tkinter", "--exclude-module", "av",
        "--exclude-module", "pystray",
        "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK), str(MAC / "main.py"),
    ], check=True, cwd=MAC)
    info = BUNDLE / "Contents" / "Info.plist"
    for key, value in (("CFBundleShortVersionString", version()),
                       ("LSMinimumSystemVersion", "12.0"), ("NSHumanReadableCopyright", "Copyright (c) 2026 IbnKabed")):
        subprocess.run(["plutil", "-replace", key, "-string", value, str(info)], check=True)
    for name in ("LICENSE", "NOTICE"):
        shutil.copy(REPO / name, BUNDLE / "Contents" / "Resources" / f"{name}.txt")
    # A new build number each time, written before the signature.
    subprocess.run([sys.executable, str(REPO / "ci" / "version_guard.py"), "number", str(info)], check=True)
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(BUNDLE)], check=True)   # ad hoc


def build_dmg() -> None:
    stage = WORK / "dmg"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    subprocess.run(["ditto", str(BUNDLE), str(stage / BUNDLE.name)], check=True)
    (stage / "Applications").symlink_to("/Applications")
    DMG.unlink(missing_ok=True)
    subprocess.run(["hdiutil", "create", "-volname", NAME, "-srcfolder", str(stage), "-ov", "-format", "UDZO", str(DMG)],
                   check=True)


if __name__ == "__main__":
    build_app()
    build_dmg()
    print(DMG, DMG.stat().st_size)
