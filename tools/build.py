"""Builds Locational Pro for release.

    python tools/build.py app        the program folder        dist/LocationalPro/
    python tools/build.py setup      the installer             dist/LocationalPro-Setup.exe   (needs Inno Setup 6)
    python tools/build.py site       the installer, cut into parts the site serves   cloud/site/_dl/
    python tools/build.py all        the three, in order
    python tools/build.py phoneapps  the Locational phone apps the service gives subscribers   cloud/site/_apps/
                                     (iPhone: the latest "Build IPA" of the private app repo; Android: its release
                                     APK, built first with gradle assembleRelease in that repo's android/ folder)
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP, DIST, WORK = ROOT / "app", ROOT / "dist", ROOT / "build"
SETUP = DIST / "LocationalPro-Setup.exe"
CORE = ROOT / "core" / "target" / "release" / "dlcore.exe"     # the signing engine shared with Downloadal
PHONE_REPO = "ibnkabed/locational.app"
PHONE_SRC = ROOT.parents[1] / "iOS" / "الجوال" / "Locational App"
PART = 20 * 1024 * 1024          # Cloudflare serves static files up to 25 MiB each
ISCC = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe",
        Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe"), Path(r"C:\Program Files\Inno Setup 6\ISCC.exe")]


def version() -> str:
    sys.path.insert(0, str(APP))
    from lpro.paths import VERSION
    return VERSION


def build_app() -> None:
    if not CORE.exists():
        raise SystemExit("dlcore.exe is missing: run cargo build --release in core/ first.")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "LocationalPro",
        "--icon", str(APP / "assets" / "app.ico"), "--version-file", str(ROOT / "tools" / "version_info.txt"),
        "--add-data", f"{APP / 'static'};static", "--add-data", f"{APP / 'assets'};assets",
        "--add-binary", f"{CORE};bin",
        "--collect-all", "pymobiledevice3", "--collect-all", "pytun_pmd3", "--recursive-copy-metadata", "pymobiledevice3", "--collect-submodules", "uvicorn", "--hidden-import", "pystray._win32",
        "--exclude-module", "pytest", "--exclude-module", "IPython", "--exclude-module", "tkinter", "--exclude-module", "av",
        "--distpath", str(DIST), "--workpath", str(WORK), "--specpath", str(WORK), str(APP / "main.py"),
    ], check=True, cwd=APP)
    for name in ("LICENSE", "NOTICE"):
        if (ROOT / name).exists():
            shutil.copy(ROOT / name, DIST / "LocationalPro" / f"{name}.txt")


def build_setup() -> None:
    iscc = next((p for p in ISCC if p.exists()), None)
    if iscc is None:
        raise SystemExit("Inno Setup 6 (ISCC.exe) was not found.")
    subprocess.run([str(iscc), "/Qp", f"/DAppVersion={version()}", f"/DSourceDir={DIST / 'LocationalPro'}",
                    f"/DOutputDir={DIST}", f"/DIconFile={APP / 'assets' / 'app.ico'}", str(ROOT / "tools" / "setup.iss")], check=True)


def build_site() -> None:
    out = ROOT / "cloud" / "site" / "_dl"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    data = SETUP.read_bytes()
    parts = []
    for i in range(0, len(data), PART):
        name = f"setup.{i // PART:03d}.part"
        (out / name).write_bytes(data[i:i + PART])
        parts.append(name)
    manifest = {"name": SETUP.name, "version": version(), "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), "parts": parts}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


def build_phone_apps() -> None:
    out = ROOT / "cloud" / "site" / "_apps"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    work = WORK / "phone-app"
    shutil.rmtree(work, ignore_errors=True)
    run = json.loads(subprocess.run(["gh", "run", "list", "-R", PHONE_REPO, "--workflow", "build.yml", "--status", "success",
                                     "-L", "1", "--json", "databaseId"], capture_output=True, text=True, check=True).stdout)
    if not run:
        raise SystemExit("No successful iPhone build yet.")
    subprocess.run(["gh", "run", "download", str(run[0]["databaseId"]), "-R", PHONE_REPO, "-n", "Locational", "-D", str(work)], check=True)
    ipa = work / "Locational-unpaired.ipa"
    expected = (work / "Locational-unpaired.ipa.sha256").read_text().split()[0].lower()
    if hashlib.sha256(ipa.read_bytes()).hexdigest() != expected:
        raise SystemExit("The iPhone build does not match its checksum.")
    shutil.copy(ipa, out / "Locational.ipa")
    apk = PHONE_SRC / "android" / "app" / "build" / "outputs" / "apk" / "release" / "app-release.apk"
    if apk.exists():
        shutil.copy(apk, out / "Locational.apk")
    else:
        print("No release APK yet: build it in", apk.parents[5], "(gradle assembleRelease); the Android app is skipped.")
    manifest = {}
    for f in sorted(out.iterdir()):
        if f.suffix not in (".ipa", ".apk"):
            continue
        data, stem, parts = f.read_bytes(), f.suffix[1:], []
        for i in range(0, len(data), PART):
            name = f"{stem}.{i // PART:03d}.part"
            (out / name).write_bytes(data[i:i + PART])
            parts.append(name)
        manifest[f.name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "parts": parts}
        f.unlink()
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else "all"
    if step in ("app", "all"):
        build_app()
    if step in ("setup", "all"):
        build_setup()
    if step in ("site", "all"):
        build_site()
    if step == "phoneapps":
        build_phone_apps()
