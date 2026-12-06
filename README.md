# Locational Pro

A developer tool for Windows that sets the GPS location of your iPhone from your PC, over Wi-Fi, using Apple's own developer location service. Test location-based apps from your desk: pick a point on the map, press **Go**, and the whole phone reports that location. One click brings the real location back.

**Download and subscribe:** https://locational-pro.pages.dev

- A small window above the clock; the tray icon shows the state.
- Search a place, paste coordinates or a Google Maps link, or click the map.
- Favorites and recent places.
- No jailbreak. No cable after the first pairing.

## Requirements

- Windows 10 or 11, 64-bit
- The Apple Devices app (free, Microsoft Store)
- iOS 17.4 or later: iPhone XS, XR and every newer iPhone
- Developer Mode turned on in the iPhone's Settings
- PC and iPhone on the same Wi-Fi network
- An internet connection while the app is in use

## Pricing

Free for one hour, then $5 a month. A license key works on one PC. The app checks its license online and does not work offline.

## Source

This repository holds the source of the app (`app/`), its license service and site (`cloud/`) and the build tools (`tools/`).

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m pytest -q app\tests
.venv\Scripts\python tools\build.py app
```

`tools\build.py setup` builds the installer and needs Inno Setup 6.

## License

Locational Pro is free software under the GNU General Public License v3.0; see `LICENSE` and `NOTICE`. It is built on [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) (GPL-3.0).

Copyright (c) 2026 IbnKabed
