# Nifty Live Option Chain — REST expiry discovery + Upstox V3 WebSocket

This build keeps the uploaded dashboard's original HTML/CSS layout and existing charts, alarms, controls and calculations. It replaces the old `/api/chain` polling loop with a persistent Upstox Market Data Feed V3 connection and a browser WebSocket (Socket.IO over WebSocket transport only).

## Data flow

1. `GET /api/expiries` calls Upstox's expiry discovery endpoint. The result is cached by the server for six hours.
2. The app downloads/caches Upstox's public NSE BOD instrument master (`https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz`) to map every CE/PE contract to an instrument key. This is a public static instrument file, not an authenticated Upstox REST API endpoint.
3. The backend requests a V3 Market Data Feed authorization URL and opens one persistent Upstox WebSocket connection.
4. The backend subscribes to every available NIFTY CE/PE strike for E1, E2 and E3, plus one shared `NSE_INDEX|Nifty 50` spot instrument.
5. Incoming binary Protobuf messages are decoded in `protobuf_decoder.py`. Each expiry is calculated independently and pushed to the browser.
6. Expiry changes cause subscription deltas (unsubscribe old keys, subscribe new keys); there is no timed market-data polling.

## Upstox REST call budget

The backend enforces a hard rolling budget of **200 authenticated Upstox REST requests per rolling 30 minutes**.

- Normal startup: 1 expiry discovery request + 1 V3 WebSocket authorization request.
- Reconnect: another authorization request; retries use exponential backoff.
- Expiry discovery is cached for six hours.
- No option-chain REST calls and no spot-quote REST calls.
- `/api/status` reports the number of authenticated Upstox REST calls made by this running process in the last 30 minutes.

The V3 authorization endpoint is an unavoidable control-plane REST request needed to obtain the one-time WebSocket URL. Thus, REST is used for expiry discovery and WebSocket authorization only; all market data itself is WebSocket. The public instrument-master file download is not counted as an authenticated Upstox API call.

## Full-mode subscription limit

Upstox documents a combined Full-mode subscription limit of 1,500 instrument keys. The app counts all selected expiry contracts plus NIFTY spot before subscribing. If the requested complete set exceeds 1,500, the app reports the exact count and refuses to silently omit strikes. It does not claim to stream contracts it could not subscribe to.

## Setup

1. Install Python 3.10 or newer.
2. Copy `credentials.example.json` to `credentials.json` and paste your Upstox access token, or set the `UPSTOX_ACCESS_TOKEN` environment variable.
3. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

4. Start the app:

   ```bash
   python app.py
   ```

   On Windows, `run.bat` starts the app.
5. Open `http://127.0.0.1:50001`. The default bind address is `127.0.0.1` and the default port is `50001`. You can override them with the `HOST` and `PORT` environment variables.

The server needs outbound internet access to reach Upstox's REST authorization/expiry endpoints, the public NSE instrument-master asset and the Upstox WebSocket service. The browser needs access to the Socket.IO client CDN used by the original page integration.

## Files

- `app.py` — Flask app, expiry discovery, REST budget, persistent V3 WebSocket client and browser push.
- `instrument_manager.py` — complete-strike instrument-key selection from the public NSE master.
- `protobuf_decoder.py` — binary V3 Protobuf decoder built from the published V3 feed field schema.
- `templates/index.html` — original dashboard UI with polling removed and WebSocket events wired in.
- `data/` — cached instrument master (created automatically).

## Validation / limitations

- Python syntax and local Protobuf decode smoke tests are run before packaging.
- Live authentication, market-hours tick delivery and your personal Upstox plan cannot be verified without your access token and a live Upstox session.
- Full-mode complete-strike subscription works only when all instruments fit Upstox's published limit. If not, the app reports the limit instead of silently narrowing the strike set.
- This app is a market-data display, not an order execution system.

The `MarketDataFeedV3.proto` schema is included for reference. The runtime decoder builds the fields used by this dashboard dynamically from the V3 wire schema and safely ignores unneeded/unknown protobuf fields.


## Chart history retention

- The dashboard keeps a rolling **7-hour** chart history independently for E1, E2 and E3.
- It records at most one sample per expiry every **3 seconds** (8,400 points per expiry over 7 hours).
- The hard cap is 8,400 points per expiry / 25,200 points total; points older than 7 hours are pruned automatically.
- Chart history remains in browser `localStorage` and is reset on a new local calendar day, matching the existing daily-history behavior.


## WebSocket heartbeat stability

- The client does not originate periodic WebSocket pings (`ping_interval=0`).
- Upstox V3 sends standard server-side ping frames when the feed is idle; `websocket-client` automatically responds with pong frames.
- Ping/pong callbacks are logged at DEBUG level for heartbeat diagnostics.
- Reconnection backoff resets after a connection has remained up for at least 60 seconds.


## Android WebView app

A Java + Gradle WebView wrapper is provided in `android-app/`. It loads the same dashboard from `android-app/app/src/main/assets/index.html`; see `android-app/README-ANDROID.md` for the fully on-device build and embedded Python backend. Its foreground Android service now keeps the Python WebSocket monitor alive independently of the WebView, restores selected expiries, evaluates saved alarm limits in Python, and posts native notifications/repeating alarm sound. The rolling authenticated Upstox REST budget remains 200 calls per 30 minutes; the service checks only a local loopback alarm-state endpoint and adds no Upstox polling.

Dashboard parity copies are maintained at `web-app/templates/index.html` and `android-app/app/src/main/assets/index.html`; run `android-app/verify-dashboard-parity.sh` after any dashboard UI edit.

## Android (fully on-device)

The `android-app/` project embeds the Python backend with Chaquopy and runs Flask-SocketIO locally on the phone at `127.0.0.1:50001`. No separate computer/server or LAN backend is required. See `android-app/README-ANDROID.md` for setup and build instructions. Internet is still required for Upstox market data and initial dependency/build downloads.

## AI historical-data retention

- The AI SQLite market-snapshot history has a **minimum retention target of 365 distinct market-data collection dates (trading days)**.
- The current policy is safer than a rolling 365-day purge: market snapshots and prediction outcomes are retained indefinitely; automatic deletion is disabled.
- The Android AI Training Monitor reports the number of stored collection dates, oldest date, newest date, and whether the 365-trading-day minimum has been reached.
- This AI database is separate from the dashboard's short rolling chart-display cache; chart points may be pruned from the display cache without deleting AI training history.
- Android stores the AI SQLite database in the app-private `files/nifty-data/intelligence/` directory. Back it up before uninstalling the app or clearing app data.
