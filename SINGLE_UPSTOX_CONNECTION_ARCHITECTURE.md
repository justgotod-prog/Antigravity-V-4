# Single Upstox WebSocket connection architecture

## Connection ownership

The Python backend process owns the Upstox V3 market-data WebSocket. `app.py`
creates one module-level `market_stream = UpstoxMarketStream()` instance.
The instance starts its `upstox-v3-stream` worker only once (`worker_started`)
and maintains the shared subscription set and tick cache. Browser tabs do not
connect to Upstox directly.

## Multiple browser tabs

Each browser tab opens its own Socket.IO client connection to the Flask-SocketIO
server. These are dashboard-to-backend connections, not Upstox connections.
Each tab may send `set_expiries`; the shared backend manager applies a delta to
the existing Upstox subscription. The `worker_started` guard prevents another
Upstox connection worker from being started for each tab. Market snapshots are
broadcast by the backend to all connected Socket.IO clients.

## Android

The Android embedded backend uses the same `app.py` implementation and therefore
uses its own one Upstox connection when running as a separate backend instance.
It does not create one Upstox connection per WebView page. A separately running
web backend and Android backend are separate processes and each has its own
Upstox connection; they cannot share a process-local socket automatically.

## Deployment requirement

Run one active market-data backend process for a given Upstox account/feed. Do
not run multiple Flask/Gunicorn workers or replicas against the same feed unless
a dedicated cross-process singleton/leader mechanism is introduced. Multiple
browser tabs connecting to the same backend process are supported.

## Data flow

`Upstox V3 WebSocket -> UpstoxMarketStream -> shared tick/cache + calculations
-> Flask-SocketIO broadcast -> all browser tabs / WebView clients`
