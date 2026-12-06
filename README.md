# Locational Pro

A developer tool for Windows that sets the GPS location of your iPhone from your PC, over Wi-Fi, using Apple's own developer location service. Test location-based apps from your desk: pick a point on the map, press **Go**, and the whole phone reports that location. One click brings the real location back.

**Download and subscribe:** https://locational-pro.pages.dev

<p align="center"><img src="cloud/site/img/window.png" width="330" alt="The Locational Pro window: the paired iPhone, a pinned place, the map and the Go button"></p>

- A small window above the clock; the tray icon shows the state.
- Search a place, paste coordinates or a Google Maps link, or click the map.
- Favorites and recent places.
- No jailbreak. No cable after the first pairing.

## How it works

| 1. Pair | 2. Find | 3. Go | 4. Restore |
|---|---|---|---|
| <img src="video/stills/01-paired.png" width="200" alt="The paired iPhone"> | <img src="video/stills/03-results.png" width="200" alt="Search results"> | <img src="video/stills/05-moved.png" width="200" alt="The iPhone moved"> | <img src="video/stills/08-restored.png" width="200" alt="Real location restored"> |
| Connect the iPhone by cable once. After that it is reached over Wi-Fi. | Type a place, paste coordinates or a Google Maps link, or click the map. | Press Go: the whole phone reports the new location, in every app. | One click brings the real location back. |

It is a developer tool: use it to test your own apps on devices you own (geofencing, region-specific content, delivery and ride apps, maps, AR).

## Install

1. Download `LocationalPro-Setup.exe` from https://locational-pro.pages.dev and run it (no administrator rights needed).
2. Install the free Apple Devices app from the Microsoft Store.
3. On the iPhone turn on Settings > Privacy & Security > Developer Mode.
4. Open Locational Pro from its icon beside the clock, connect the iPhone by cable once and accept "Trust This Computer".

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
