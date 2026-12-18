# Android dashboard packaging and resize-handler verification

The Android embedded Flask app is loaded from `android-app/app/src/main/python/app.py`.
Its `/` route calls `render_template("index.html")`, so Flask must find the dashboard
at `android-app/app/src/main/python/templates/index.html`. This file is kept byte-for-byte
identical to the canonical root `index.html` and the desktop, web, and Android WebView
asset copies.

The N / E1 / E2 / E3 card resize implementation is part of the shared dashboard. The
verification test checks that the Resize ON/OFF control, card-handle creation, pointer
down/move/up/cancel handlers, touch-action behavior, and render-time resize application
remain present and that all dashboard copies stay synchronized.

Run from the repository root:

```sh
sh android-app/verify-dashboard-parity.sh
pytest -q
```
