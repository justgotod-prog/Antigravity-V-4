# NIFTY Live Android — fully on-device build

## Architecture

The APK embeds the Python backend with Chaquopy and starts Flask-SocketIO on `127.0.0.1:50001`. The WebView loads the dashboard from `app/src/main/assets/index.html`; API and Socket.IO traffic goes to that local loopback service. The phone needs internet access and a valid Upstox access token for live data.

## Embedded runtime

`app/src/main/python/` contains the same backend used by desktop:

- `app.py` — Flask API, existing Upstox V3 WebSocket feed, calculations and Socket.IO events.
- `instrument_manager.py` — public instrument-master cache and expiry/contract lookup.
- `protobuf_decoder.py` — Upstox V3 binary feed decoder.
- `android_server.py` — embedded backend lifecycle, timezone and app-private data-directory setup.
- `intelligence/store.py` — separate one-minute E1/E2/E3 market-observation collector.
- `intelligence/daily_forecasts.py` — the new daily target-based forecast engine.

The old 20/30/60-minute prediction engine, trainer, predictor, model tables, scoring APIs and dashboard controls have been removed. On startup, only the old forecast-specific tables are dropped from the market-intelligence database; market snapshots and collector state remain intact. The new forecast database is separate and starts empty.

## New NIFTY Daily Self-Learning AI Engine

- Default target ±40 NIFTY points, configurable from the dashboard.
- Directional output: UP, DOWN or NO TRADE.
- Dynamic E1/E2/E3 weights are derived from live Total Investment and captured at generation.
- UP tracks the exact E1 ATM CALL; DOWN tracks the exact E1 ATM PUT. The selected contract is not rolled while the forecast is active.
- One active forecast at a time; completed forecast cards remain visible for the current trading day.
- Outcomes: TARGET ACHIEVED, WRONG DIRECTION, EXPIRED — TARGET NOT ACHIEVED, MANUALLY CLOSED.
- Only completed target outcomes train the new model. Chronological validation and empirical confidence calibration are used; confidence is withheld during warm-up.
- Timestamps are stored in UTC and displayed in IST.

The Android backend stores market observations under `files/nifty-data/intelligence/` and new daily forecast history/model data under `files/nifty-data/daily-ai/`. Both stores are app-private. No second Upstox WebSocket or broker polling loop is created by the AI engine.

## AndroidBridge and native features

The existing native bridge supports token storage, screen-on state, alarm start/stop, notifications and the foreground monitor service. The service keeps the embedded Python backend alive independently of the dashboard WebView and checks only local loopback alarm state. Android battery policies, force-stop and network loss can still interrupt monitoring.

## Build

1. Open `android-app/` in Android Studio.
2. Use JDK 17 and Android SDK Platform 35; allow Gradle/Chaquopy to download dependencies.
3. Build and install the debug APK (minimum Android API 24).
4. Launch NIFTY Live and enter a valid Upstox access token in the native token dialog.

## Canonical sources and Android synchronization

The repository-root files are canonical: `index.html`, the root Python modules,
and `intelligence/*.py`. Android still packages physical copies because the
WebView assets, Flask template loader, and Chaquopy runtime each consume files
from Android-specific source directories. Do not edit those Android mirrors
independently.

After changing a canonical dashboard or Python file, run:

```bash
bash android-app/sync-android-sources.sh
bash android-app/verify-dashboard-parity.sh
```

The sync script updates all four dashboard mirrors (including the Android
Flask template at `app/src/main/python/templates/index.html`) and all mirrored
backend modules. The parity script checks every dashboard mirror, all three
root backend modules, and every `intelligence/*.py` module. GitHub Actions runs
the Python test suite and parity check before starting the Android build.

## Validation status

Python unit tests, Python compilation, inline JavaScript syntax and dashboard parity can be checked in the project environment. An actual Gradle APK build, live Upstox session and physical-device rotation/background test require Android Studio, credentials and a device.

## GitHub Actions

The repository includes `.github/workflows/android-debug-apk.yml`. Push to GitHub and download `NIFTY-Live-Android-APK` from the successful workflow run under **Actions**.
