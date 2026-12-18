# NIFTY Project — Audit Corrections

## Corrections applied

1. **N card width:** Removed the later 220 px `max-width` override so the N card can use the same browser resize width range as E1/E2/E3.
2. **Axis-specific resizing:** Right-edge drags now persist width only; bottom-edge drags persist height only; corner drags persist both. An already-customized other axis is preserved.
3. **Android token storage:** New token writes use AES-GCM with a non-exportable Android Keystore key. Saving fails closed if encryption fails; no new plaintext fallback is written. On upgrade, the app attempts a one-time migration from the prior encrypted preference store and the legacy plaintext fallback, then deletes the legacy preference files after successful encrypted storage.
4. **GitHub artifact instructions:** README artifact names now match the workflow's exact artifact name: `NIFTY-Live-Android-APK`.

## Verification performed

- Python compilation: passed.
- Python tests at the time: 39 passed (superseded by the current audit run below).
- Five dashboard HTML copies: byte-identical; parity script passed.
- Inline JavaScript: all 4 scripts in each of the 4 HTML copies passed `node --check`.
- `SecureTokenStore.java`: compiled with `javac` against minimal Android/AndroidX API stubs to check Java syntax and method/type usage.
- ZIP integrity: checked after packaging.

## Not verified in this environment

- Full Android Gradle/APK build (Gradle wrapper is not included and Gradle/Android SDK are unavailable here).
- Physical-device token migration, Android Keystore behavior, WebView interaction, live Upstox WebSocket, and background service behavior.

A successful GitHub Actions Android build and a device test are still required before treating the APK as device-verified.


## Follow-up audit (December 2026)

- Added the Android-packaged `static/nifty-socketio-fallback.js` to both the source
  synchronization script and parity verification.
- Restricted default HTTP and Socket.IO CORS origins to the local dashboard
  origins (`127.0.0.1:50001` and `localhost:50001`). Opaque `null` origins are
  rejected because sandboxed frames can obtain them. Other deployments must
  explicitly configure `CORS_ORIGINS` as a
  comma-separated allowlist. Wildcard CORS is no longer the default.
- Added regression tests for local/blocked CORS origins and fallback-client parity.
- Current local audit run: 69 Python tests passed, 6 skipped. The additional
  HTTP CORS runtime test is enabled but skipped locally because Flask and
  Flask-SocketIO are not installed in this offline audit environment; CI installs
  `requirements.txt` and will execute it. 14 mirrored dashboard, fallback-client,
  backend, and intelligence-package files passed parity.
- Five dashboard HTML copies: 25 inline JavaScript blocks passed `node --check`;
  the bundled fallback client also passed `node --check`. Workflow YAML parsed.
- Python compilation passed for canonical and Android-mirrored modules.
- Android Gradle/APK build and physical-device tests were not run in this
  environment (Gradle/Android SDK unavailable).

## 12. Single Upstox connection across multiple dashboard tabs
- Confirmed the backend owns one module-level `UpstoxMarketStream` instance per backend process.
- Confirmed `worker_started` prevents repeated browser `set_expiries` events from starting additional Upstox connection workers.
- Browser tabs each maintain their own Flask-SocketIO client connection; these are dashboard transport connections, not additional Upstox connections.
- Added `SINGLE_UPSTOX_CONNECTION_ARCHITECTURE.md` documenting the data flow and deployment constraint, plus regression tests for singleton ownership, worker-start guard, and Socket.IO broadcast behavior.
- Important deployment constraint: run one active backend process/worker for the feed. Multiple independent backend processes (for example, separate web and Android backends) each own a separate Upstox connection; cross-process sharing would require a dedicated broker/leader service and is not silently claimed here.
- Validation: `PYTHONPATH=. pytest -q` — 72 passed, 6 skipped; `android-app/verify-dashboard-parity.sh` — all parity checks passed.
