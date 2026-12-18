from __future__ import annotations
import json
import logging
import os
import queue
import random
import secrets
import socket
import sqlite3
import threading
import time
from collections import deque
from datetime import datetime, timezone

import requests
import websocket
from flask import Flask, jsonify, render_template, request
from flask_socketio import SocketIO, emit

from instrument_manager import instrument_master
from protobuf_decoder import decode_feed
from intelligence.store import IntelligenceStore, MinuteCollector
from intelligence.nse_expiries import fetch_nse_nifty_expiries
from intelligence.market_session import market_session_status
from intelligence.daily_forecasts import DailyForecastEngine

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
log = logging.getLogger("nifty-live")
app = Flask(__name__)
# Never ship a predictable Flask signing secret. Deployments should set
# FLASK_SECRET_KEY; embedded/local runs get a per-process cryptographic secret.
app.config["SECRET_KEY"] = os.environ.get("FLASK_SECRET_KEY") or secrets.token_urlsafe(32)
if not os.environ.get("FLASK_SECRET_KEY"):
    log.warning("FLASK_SECRET_KEY is unset; using an ephemeral per-process secret")

def _configured_cors_origins():
    # Keep the embedded/local default scoped to the loopback dashboard origins.
    # Deployments that intentionally need another origin can provide a
    # comma-separated CORS_ORIGINS allowlist.
    configured = os.environ.get("CORS_ORIGINS", "")
    if configured.strip():
        return [origin.strip() for origin in configured.split(",") if origin.strip()]
    return ["http://127.0.0.1:50001", "http://localhost:50001"]


_CORS_ALLOWED_ORIGINS = _configured_cors_origins()
socketio = SocketIO(app, cors_allowed_origins=_CORS_ALLOWED_ORIGINS, async_mode="threading", ping_interval=25, ping_timeout=60)


@app.after_request
def add_local_webview_cors(response):
    # Same-origin requests need no CORS headers. Cross-origin requests are
    # allowed only from the explicit local/deployment allowlist, never '*'.
    origin = request.headers.get("Origin")
    if origin in _CORS_ALLOWED_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers.add("Vary", "Origin")
    # Dashboard scripts/styles are bundled locally. Prevent remote frames,
    # plugins, and third-party script injection into the WebView bridge origin.
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
        "font-src 'self' data:; connect-src 'self' ws: wss:; "
        "frame-src 'none'; frame-ancestors 'none'; object-src 'none'; "
        "base-uri 'self'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


# Android foreground/background alarm bridge state. The WebView remains the
# source of truth for live alarm evaluation; it pushes the current state here
# so the foreground service can mirror notifications and tones while hidden.
_android_bridge_lock = threading.RLock()
_android_alarm_config = {"slots": {}}
_android_service_metrics = {}
_android_alarm_event_id = 0
_android_alarm_event = None
_android_alarm_active = False
_android_alarm_acknowledged = False
_android_alarm_signature = None
_android_last_metrics_push_at = 0.0


def set_alarm_config_json(config_json: str) -> dict:
    """Receive expiry-wise alarm thresholds from the Android WebView bridge."""
    global _android_alarm_config
    try:
        parsed = json.loads(config_json or "{}")
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid alarm configuration JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Alarm configuration must be a JSON object")
    slots = parsed.get("slots", {})
    if not isinstance(slots, dict):
        raise ValueError("Alarm configuration 'slots' must be an object")
    normalized = {}
    for slot in ("e1", "e2", "e3"):
        value = slots.get(slot, {})
        if not isinstance(value, dict):
            continue
        normalized[slot] = {
            "expiry": str(value.get("expiry") or ""),
            "enabled": bool(value.get("enabled", False)),
            "upper": _finite_number(value.get("upper")),
            "lower": _finite_number(value.get("lower")),
            "max": _finite_number(value.get("max")),
            "min": _finite_number(value.get("min")),
        }
    with _android_bridge_lock:
        _android_alarm_config = {"slots": normalized}
        return json.loads(json.dumps(_android_alarm_config))


def _finite_number(value):
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None


def set_service_metrics_json(metrics_json: str) -> dict:
    """Receive live dashboard metrics and publish new alarm events to Android."""
    global _android_service_metrics, _android_alarm_event_id
    global _android_alarm_event, _android_alarm_active
    global _android_alarm_acknowledged, _android_alarm_signature
    global _android_last_metrics_push_at
    try:
        parsed = json.loads(metrics_json or "{}")
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid service metrics JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Service metrics must be a JSON object")

    active = bool(parsed.get("alarmActive", False))
    reason = str(parsed.get("reason") or "NIFTY alarm triggered").strip()
    spot = parsed.get("spot")
    signature = reason
    with _android_bridge_lock:
        _android_last_metrics_push_at = time.monotonic()
        _android_service_metrics = parsed
        if not active:
            _android_alarm_active = False
            _android_alarm_acknowledged = False
            _android_alarm_signature = None
            _android_alarm_event = None
        elif not _android_alarm_acknowledged:
            if not _android_alarm_active or signature != _android_alarm_signature:
                _android_alarm_event_id += 1
                _android_alarm_event = {
                    "id": _android_alarm_event_id,
                    "message": reason or "NIFTY alarm triggered",
                    "spot": spot,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                _android_alarm_signature = signature
            _android_alarm_active = True
        return {"received": True, "alarm_active": _android_alarm_active,
                "event_id": _android_alarm_event_id}

UPSTOX_V2 = "https://api.upstox.com/v2"
UPSTOX_V3 = "https://api.upstox.com/v3"
NIFTY_KEY = "NSE_INDEX|Nifty 50"
CREDENTIALS_FILE = os.environ.get("UPSTOX_CREDENTIALS_FILE", "credentials.json")
FULL_MODE_LIMIT = 1500  # Upstox V3 combined subscription limit for Full mode.
REST_BUDGET_MAX = 200
REST_BUDGET_WINDOW = 30 * 60
EXPIRY_CACHE_SECONDS = 6 * 60 * 60


def get_access_token():
    token = os.environ.get("UPSTOX_ACCESS_TOKEN", "").strip()
    if token:
        return token
    try:
        with open(CREDENTIALS_FILE, "r", encoding="utf-8") as handle:
            return str(json.load(handle).get("access_token", "")).strip()
    except Exception:
        return ""


class RestCallBudget:
    """Persistent hard cap of 200 authenticated Upstox REST calls per rolling 30 minutes."""
    def __init__(self):
        from pathlib import Path
        self.lock = threading.Lock()
        data_dir = Path(os.environ.get("NIFTY_DATA_DIR", str(Path(__file__).parent / "data")))
        self.path = data_dir / "upstox_rest_calls.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.calls = deque()
        try:
            self.calls.extend(float(x) for x in json.loads(self.path.read_text("utf-8")) if float(x) > time.time() - REST_BUDGET_WINDOW)
        except Exception:
            pass

    def _save(self):
        self.path.write_text(json.dumps(list(self.calls)), encoding="utf-8")

    def acquire(self):
        while True:
            with self.lock:
                now = time.time()
                while self.calls and now - self.calls[0] >= REST_BUDGET_WINDOW:
                    self.calls.popleft()
                if len(self.calls) < REST_BUDGET_MAX:
                    # Persist before issuing the HTTP request so failures/restarts still count.
                    self.calls.append(now)
                    self._save()
                    return
                wait_for = REST_BUDGET_WINDOW - (now - self.calls[0]) + 0.25
            log.warning("Upstox REST budget exhausted; delaying request %.1fs", wait_for)
            time.sleep(max(1.0, wait_for))

    def count(self):
        with self.lock:
            now = time.time()
            pruned = False
            while self.calls and now - self.calls[0] >= REST_BUDGET_WINDOW:
                self.calls.popleft()
                pruned = True
            if pruned:
                self._save()
            return len(self.calls)

rest_budget = RestCallBudget()
_expiry_cache = {"value": None, "at": 0.0}
_expiry_lock = threading.Lock()


def upstox_rest_get(url, timeout=15):
    token = get_access_token()
    if not token:
        raise RuntimeError("Missing Upstox access token. Configure credentials.json or UPSTOX_ACCESS_TOKEN.")
    rest_budget.acquire()
    response = requests.get(url, headers={"Accept": "application/json", "Authorization": f"Bearer {token}"}, timeout=timeout)
    response.raise_for_status()
    return response.json()


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/expiries")
def api_expiries():
    """NSE-first NIFTY expiry discovery; no authenticated Upstox expiry call."""
    with _expiry_lock:
        if _expiry_cache["value"] and time.time() - _expiry_cache["at"] < EXPIRY_CACHE_SECONDS:
            return jsonify({"expiries": _expiry_cache["value"], "cached": True, "source": _expiry_cache.get("source", "cache")})
        expiries = fetch_nse_nifty_expiries(timeout=3)
        source = "nse_india"
        if not expiries:
            try:
                expiries = instrument_master.expiries()
                source = "public_instrument_master_fallback"
            except Exception as exc:
                log.exception("NSE and instrument-master expiry discovery failed")
                return jsonify({"error": "NSE expiry discovery failed and instrument-master fallback is unavailable.", "details": str(exc)}), 502
        if not expiries:
            return jsonify({"error": "No NIFTY expiry dates were returned by NSE or the instrument master."}), 502
        _expiry_cache.update(value=expiries, at=time.time(), source=source)
        return jsonify({"expiries": expiries, "cached": False, "source": source})

@app.route("/api/ai/status")
def api_ai_status():
    status = intelligence_store.status()
    status["daily_ai"] = daily_forecast_engine.status()
    status.update({"collector_running": bool(intelligence_collector._thread and intelligence_collector._thread.is_alive()),
                   "upstox_connected": market_stream.connected,
                   "market_session": market_session_status(),
                   "selected_expiries": market_stream.selection,
                   "message": "New daily target-based AI engine. The legacy horizon-based forecast engine has been removed."})
    if not status["market_session"].get("is_open") and daily_forecast_engine.has_active():
        snapshots = _latest_market_snapshots()
        if snapshots:
            daily_forecast_engine.on_market_update(snapshots, market_stream.option_quote, market_open=False)
            status["daily_ai"] = daily_forecast_engine.status()
    return jsonify(status)


@app.route("/api/ai/forecast", methods=["POST"])
def api_ai_forecast():
    try:
        session = market_session_status()
        if not session.get("is_open"):
            return jsonify({"status": "market_closed", "reason": session.get("message", "NSE market is closed.")}), 409
        snapshots = _live_market_snapshots()
        if not snapshots or not all(snapshots.get(slot) for slot in ("e1", "e2", "e3")):
            return jsonify({"status": "not_ready", "reason": "Live E1/E2/E3 market data is not available."}), 409
        result = daily_forecast_engine.generate(snapshots, market_stream.option_quote, source="manual")
        code = 201 if result.get("status") == "created" else 200
        return jsonify(result), code
    except Exception as exc:
        log.exception("Daily NIFTY forecast generation failed")
        return jsonify({"error": str(exc), "status": "error"}), 500


@app.route("/api/ai/config", methods=["POST"])
def api_ai_config():
    from flask import request
    try:
        body = request.get_json(silent=True) or {}
        return jsonify(daily_forecast_engine.configure(body.get("target_points")))
    except (TypeError, ValueError) as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/ai/forecasts")
def api_ai_forecasts():
    from flask import request
    try:
        limit = int(request.args.get("limit", "100"))
    except ValueError:
        limit = 100
    return jsonify({"forecasts": daily_forecast_engine.history(limit), "status": daily_forecast_engine.status()})


@app.route("/api/ai/close", methods=["POST"])
def api_ai_close():
    snapshots = _latest_market_snapshots()
    return jsonify(daily_forecast_engine.close_active(snapshots, market_stream.option_quote))


@app.route("/api/ai/snapshots")
def api_ai_snapshots():
    from flask import request
    slot = (request.args.get("slot") or "").lower()
    try:
        limit = int(request.args.get("limit", "180"))
    except ValueError:
        limit = 180
    snapshots = intelligence_store.recent(limit=limit, slot=slot)
    return jsonify({"snapshots": snapshots, "count": len(snapshots)})


@app.route("/api/last-snapshot")
def api_last_snapshot():
    """Return the latest stored snapshot for each expiry for clearly stale display."""
    latest = {}
    for slot in ("e1", "e2", "e3"):
        rows = intelligence_store.recent(limit=1, slot=slot)
        if rows:
            row = rows[0]
            latest[slot] = {"observed_at": row.get("observed_at"), "expiry": row.get("expiry_date"),
                            "usable": bool(row.get("is_usable")), "data": row.get("data") or {}}
    return jsonify({"snapshots": latest, "stale": True})


@app.route("/api/alarm-state", methods=["GET", "OPTIONS"])
def api_alarm_state():
    """State polled by Android LiveMonitorService for background alarms."""
    with _android_bridge_lock:
        active = bool(_android_alarm_active and not _android_alarm_acknowledged)
        event = dict(_android_alarm_event) if active and _android_alarm_event else None
        return jsonify({"active": active, "event": event,
                        "config": _android_alarm_config})


@app.route("/api/alarm-ack", methods=["POST", "OPTIONS"])
def api_alarm_ack():
    """Acknowledge the current Android alarm until WebView reports it cleared."""
    global _android_alarm_acknowledged, _android_alarm_active
    with _android_bridge_lock:
        _android_alarm_acknowledged = True
        _android_alarm_active = False
        return jsonify({"acknowledged": True, "event_id": _android_alarm_event_id})


@app.route("/api/service-metrics", methods=["GET", "OPTIONS"])
def api_service_metrics():
    """Latest dashboard metrics forwarded through AndroidBridge."""
    with _android_bridge_lock:
        return jsonify({"metrics": _android_service_metrics,
                        "alarm_config": _android_alarm_config})


@app.route("/api/status")
def api_status():
    return jsonify({
        "market_session": market_session_status(),
        "upstox_websocket": market_stream.connected,
        "subscribed_instruments": len(market_stream.active_keys),
        "rest_calls_last_30m": rest_budget.count(),
        "rest_budget_limit": REST_BUDGET_MAX,
        "polling": False,
    })


def _ltpc_from(feed):
    which = feed.WhichOneof("FeedUnion")
    if which == "ltpc":
        return feed.ltpc, None, None
    if which == "fullFeed":
        full = feed.fullFeed
        branch = full.WhichOneof("FullFeedUnion")
        if branch == "marketFF":
            mff = full.marketFF
            return (mff.ltpc if mff.HasField("ltpc") else None), mff, None
        if branch == "indexFF":
            iff = full.indexFF
            return (iff.ltpc if iff.HasField("ltpc") else None), None, iff
    if which == "firstLevelWithGreeks":
        flg = feed.firstLevelWithGreeks
        return (flg.ltpc if flg.HasField("ltpc") else None), flg, None
    return None, None, None


def _evaluate_android_alarm_fallback(data):
    """Evaluate configured upper/lower thresholds when WebView metrics are stale/absent."""
    global _android_alarm_event_id, _android_alarm_event
    global _android_alarm_active, _android_alarm_acknowledged, _android_alarm_signature
    if not data:
        return
    with _android_bridge_lock:
        if _android_last_metrics_push_at > 0 and (time.monotonic() - _android_last_metrics_push_at) <= 5.0:
            return
        config_slots = _android_alarm_config.get("slots") or {}
        if not config_slots:
            return
        breach_reason = None
        breach_spot = None
        for slot in ("e1", "e2", "e3"):
            cfg = config_slots.get(slot)
            snap = data.get(slot)
            if not cfg or not snap or not cfg.get("enabled"):
                continue
            if cfg.get("expiry") and snap.get("expiry") and str(cfg["expiry"])[:10] != str(snap["expiry"])[:10]:
                continue
            pct = _finite_number(snap.get("pct_diff"))
            if pct is None:
                continue
            upper = _finite_number(cfg.get("upper"))
            lower = _finite_number(cfg.get("lower"))
            if upper is not None and pct > upper:
                breach_reason = f"{slot.upper()} UPPER"
                breach_spot = snap.get("spot")
                break
            if lower is not None and pct < lower:
                breach_reason = f"{slot.upper()} LOWER"
                breach_spot = snap.get("spot")
                break
        if breach_reason is None:
            _android_alarm_active = False
            _android_alarm_acknowledged = False
            _android_alarm_signature = None
            _android_alarm_event = None
        elif not _android_alarm_acknowledged:
            if not _android_alarm_active or breach_reason != _android_alarm_signature:
                _android_alarm_event_id += 1
                _android_alarm_event = {
                    "id": _android_alarm_event_id,
                    "message": breach_reason,
                    "spot": breach_spot,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                _android_alarm_signature = breach_reason
            _android_alarm_active = True


class UpstoxMarketStream:
    def __init__(self):
        self.lock = threading.RLock()
        self.selection = {"e1": "", "e2": "", "e3": ""}
        self.contracts = {"e1": [], "e2": [], "e3": []}
        self.metadata_by_key = {}
        self.slot_by_key = {}
        self.ticks = {}
        self.spot = {}
        self.desired_keys = set()
        self.active_keys = set()
        self.ws_app = None
        self.connected = False
        self.worker_started = False
        self.rebuild_error = ""
        self.last_emit = 0.0
        self.emit_interval = float(os.environ.get("EMIT_INTERVAL_SECONDS", "0.25"))
        self._dirty_slots = set()
        self._emit_event = threading.Event()
        self._emitter_started = False
        self._ai_started = False
        self._ai_queue = queue.Queue(maxsize=1)
        self._reconnect_event = threading.Event()
        self._last_ws_activity_at = 0.0
        self._sub_started_at = 0.0
        self._strike_cache = {}

    def wake_reconnect(self, force_close=False):
        """Wake the Upstox connection loop immediately (e.g. after a token update)."""
        if force_close:
            with self.lock:
                ws = self.ws_app
            if ws is not None:
                try:
                    ws.close()
                except Exception:
                    pass
        self._reconnect_event.set()

    def set_expiries(self, incoming):
        selection = {slot: str((incoming or {}).get(slot) or "").strip()[:10] for slot in ("e1", "e2", "e3")}
        selected = [v for v in selection.values() if v]
        if not selected:
            return
        try:
            rows = instrument_master.contracts_for_expiries(selected)
            grouped = {slot: [] for slot in selection}
            by_key, slot_by_key = {}, {}
            for row in rows:
                matching_slots = [s for s, exp in selection.items() if exp and exp == row["expiry"]]
                if not matching_slots:
                    continue
                key = row["instrument_key"]
                by_key[key] = row
                slots_for_key = slot_by_key.setdefault(key, [])
                for slot in matching_slots:
                    grouped[slot].append(row)
                    if slot not in slots_for_key:
                        slots_for_key.append(slot)
            strike_cache = {}
            for slot, slot_rows in grouped.items():
                strikes = sorted({r["strike_price"] for r in slot_rows})
                steps = [float(strikes[i]) - float(strikes[i - 1]) for i in range(1, len(strikes))
                         if float(strikes[i]) > float(strikes[i - 1])]
                strike_cache[slot] = (strikes, min(steps) if steps else None)
            keys = set(by_key)
            keys.add(NIFTY_KEY)
            if len(keys) > FULL_MODE_LIMIT:
                msg = (f"All available strikes require {len(keys)} instruments, exceeding Upstox Full-mode combined limit "
                       f"of {FULL_MODE_LIMIT}. No contracts were silently omitted. Reduce selected expiries or use an eligible feed mode/plan.")
                self.rebuild_error = msg
                socketio.emit("subscription_error", {"error": msg, "instrument_count": len(keys), "limit": FULL_MODE_LIMIT})
                log.error(msg)
                return
            if not rows:
                raise RuntimeError("No NIFTY CE/PE contracts found in the current instrument master for selected expiries. Refresh instrument master and retry.")
            with self.lock:
                self.selection = selection
                self.contracts = grouped
                self.metadata_by_key = by_key
                self.slot_by_key = slot_by_key
                self._strike_cache = strike_cache
                self.desired_keys = keys
                self.rebuild_error = ""
                self._sub_started_at = time.monotonic()
                # Drop stale contract cache only for deselected instruments.
                self.ticks = {k: v for k, v in self.ticks.items() if k in keys}
            self._apply_subscription_delta()
            if not self.worker_started:
                self.worker_started = True
                threading.Thread(target=self._connection_loop, name="upstox-v3-stream", daemon=True).start()
            if not self._emitter_started:
                self._emitter_started = True
                threading.Thread(target=self._emit_loop, name="upstox-snapshot-emitter", daemon=True).start()
            if not self._ai_started:
                self._ai_started = True
                threading.Thread(target=self._ai_loop, name="upstox-daily-ai-worker", daemon=True).start()
            socketio.emit("subscription_updated", {
                "expiries": selection,
                "contracts": {k: len(v) for k, v in grouped.items()},
                "instrument_count": len(keys),
                "mode": "full",
            })
        except Exception as exc:
            self.rebuild_error = str(exc)
            log.exception("Could not build NIFTY subscriptions")
            socketio.emit("subscription_error", {"error": str(exc)})

    def _send_locked(self, method, keys):
        """Send a subscription command while holding self.lock.

        Returns True only when websocket-client accepted the frame for sending.
        The caller updates active_keys only after a successful send.
        """
        if not keys:
            return True
        ws = self.ws_app
        if not ws or not self.connected:
            return False
        payload = {"guid": f"nifty-{int(time.time() * 1000)}", "method": method,
                   "data": {"mode": "full", "instrumentKeys": sorted(keys)}}
        try:
            ws.send(json.dumps(payload).encode("utf-8"), opcode=websocket.ABNF.OPCODE_BINARY)
            return True
        except Exception:
            log.exception("Subscription update send failed")
            return False

    def _send(self, method, keys):
        # Keep ws_app/connected reads and the send serialized with connection
        # callbacks and subscription-delta updates.
        with self.lock:
            return self._send_locked(method, set(keys or ()))

    def _apply_subscription_delta(self):
        # Hold one lock across diff calculation, sends, and bookkeeping so a
        # concurrent reconnect/close or expiry change cannot desynchronize the
        # socket state from active_keys.
        with self.lock:
            desired = set(self.desired_keys)
            removed = self.active_keys - desired
            added = desired - self.active_keys
            if removed and self._send_locked("unsub", removed):
                self.active_keys.difference_update(removed)
            if added and self._send_locked("sub", added):
                self.active_keys.update(added)

    def _connection_loop(self):
        backoff = 1.0
        while True:
            with self.lock:
                has_desired_keys = bool(self.desired_keys)
            if not has_desired_keys:
                time.sleep(1)
                continue
            cycle_started = time.monotonic()
            try:
                auth = upstox_rest_get(f"{UPSTOX_V3}/feed/market-data-feed/authorize", timeout=15)
                ws_url = ((auth.get("data") or {}).get("authorized_redirect_uri") or "").strip()
                if not ws_url.startswith("wss://"):
                    raise RuntimeError("Upstox V3 authorization did not return a valid WSS URL")
                app_ws = websocket.WebSocketApp(
                    ws_url,
                    on_open=self._on_open,
                    on_message=self._on_message,
                    on_error=self._on_error,
                    on_close=self._on_close,
                    on_ping=self._on_ping,
                    on_pong=self._on_pong,
                )
                with self.lock:
                    self.ws_app = app_ws

                # Upstox V3 sends its own RFC6455 ping frames when the feed is idle.
                # websocket-client automatically answers server pings with pong.
                # Do not send our own periodic pings: waiting for an Upstox pong to
                # a client-originated ping caused avoidable "ping/pong timed out"
                # disconnects on some network paths.
                app_ws.run_forever(ping_interval=0, sockopt=((socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),))
            except Exception as exc:
                log.exception("Upstox WebSocket connection cycle failed: %s", exc)
                socketio.emit("connection_status", {"status": "reconnecting", "source": "upstox", "message": str(exc)})
            with self.lock:
                self.connected = False
                self.active_keys.clear()
                self.ws_app = None
            # A connection that stayed up for at least a minute is considered
            # stable; start the next retry sequence with the shortest backoff.
            if time.monotonic() - cycle_started >= 60:
                backoff = 1.0
            delay = min(60.0, backoff) + random.uniform(0, 0.35)
            self._reconnect_event.wait(timeout=delay)
            self._reconnect_event.clear()
            backoff = min(60.0, backoff * 2)

    def _on_ping(self, ws, message):
        # websocket-client automatically sends the matching pong frame.
        self._last_ws_activity_at = time.monotonic()
        log.debug("Upstox WebSocket heartbeat ping received; automatic pong handled by client")

    def _on_pong(self, ws, message):
        self._last_ws_activity_at = time.monotonic()
        log.debug("Upstox WebSocket pong received")

    def _on_open(self, ws):
        with self.lock:
            self.connected = True
            self.ws_app = ws
            self._last_ws_activity_at = time.monotonic()
            self._sub_started_at = self._last_ws_activity_at
            # A newly opened socket has no subscriptions yet. Let the normal
            # delta path mark keys active only after the subscribe send succeeds.
            self.active_keys.clear()
            keys = set(self.desired_keys)
        log.info("Upstox V3 connected; subscribing to %d instruments", len(keys))
        self._apply_subscription_delta()
        socketio.emit("connection_status", {"status": "connected", "source": "upstox", "message": f"Live feed connected · {len(keys)} instruments"})

    def _on_error(self, ws, error):
        log.error("Upstox WebSocket error: %s", error)
        socketio.emit("connection_status", {"status": "reconnecting", "source": "upstox", "message": str(error)})

    def _on_close(self, ws, code, reason):
        log.warning("Upstox WebSocket closed (%s): %s", code, reason)
        with self.lock:
            self.connected = False
            self.active_keys.clear()
        socketio.emit("connection_status", {"status": "reconnecting", "source": "upstox", "message": "Upstox feed disconnected; reconnecting"})

    def _on_message(self, ws, message):
        self._last_ws_activity_at = time.monotonic()
        if isinstance(message, str):
            # Text frames are not market-data protobuf packets.
            return
        try:
            decoded = decode_feed(message)
            changed_slots = set()
            spot_changed = False
            with self.lock:
                for key, feed in decoded.feeds.items():
                    ltpc, full, index_full = _ltpc_from(feed)
                    if ltpc is None:
                        continue
                    item = self.ticks.setdefault(key, {})
                    item.update({"ltp": float(ltpc.ltp), "close_price": float(ltpc.cp),
                                 "last_trade_time": int(ltpc.ltt), "last_trade_qty": int(ltpc.ltq)})
                    if full is not None:
                        if hasattr(full, "oi"): item["oi"] = float(full.oi)
                        if hasattr(full, "iv"): item["iv"] = float(full.iv)
                        if hasattr(full, "vtt"): item["volume"] = int(full.vtt)
                        if full.HasField("optionGreeks"):
                            item["greeks"] = {n: float(getattr(full.optionGreeks, n)) for n in ("delta", "theta", "gamma", "vega", "rho")}
                        if full.HasField("marketLevel") and full.marketLevel.bidAskQuote:
                            q = full.marketLevel.bidAskQuote[0]
                            item.update({"bid_price": float(q.bidP), "bid_qty": int(q.bidQ), "ask_price": float(q.askP), "ask_qty": int(q.askQ)})
                    elif feed.WhichOneof("FeedUnion") == "firstLevelWithGreeks":
                        f = feed.firstLevelWithGreeks
                        item.update({"oi": float(f.oi), "iv": float(f.iv), "volume": int(f.vtt)})
                        if f.HasField("firstDepth"):
                            q = f.firstDepth
                            item.update({"bid_price": float(q.bidP), "bid_qty": int(q.bidQ), "ask_price": float(q.askP), "ask_qty": int(q.askQ)})
                    if key == NIFTY_KEY:
                        spot_changed = True
                        self.spot.update({"spot": item["ltp"], "prev_close": item["close_price"],
                                          "last_trade_time": item.get("last_trade_time")})
                        if index_full is not None:
                            for candle in index_full.marketOHLC.ohlc:
                                if candle.interval in ("1d", "1D"):
                                    self.spot.update({"open": float(candle.open), "high": float(candle.high), "low": float(candle.low)})
                                    break
                        if self.spot.get("spot") is not None and self.spot.get("prev_close"):
                            change = self.spot["spot"] - self.spot["prev_close"]
                            self.spot["nifty_change"] = change
                            self.spot["nifty_change_pct"] = change / self.spot["prev_close"] * 100.0
                    elif key in self.slot_by_key:
                        changed_slots.update(self.slot_by_key[key])
                if spot_changed:
                    changed_slots.update(s for s, exp in self.selection.items() if exp)
                if changed_slots:
                    self._dirty_slots.update(changed_slots)
            if changed_slots:
                self._emit_event.set()
        except Exception:
            log.exception("Could not decode/process Upstox V3 protobuf frame")

    def _emit_loop(self):
        while True:
            self._emit_event.wait(timeout=5.0)
            wait_for = self.emit_interval - (time.monotonic() - self.last_emit)
            if wait_for > 0:
                time.sleep(wait_for)
            with self.lock:
                self._emit_event.clear()
                slots = set(self._dirty_slots)
                self._dirty_slots.clear()
                ws = self.ws_app
                connected = self.connected
                last_activity = self._last_ws_activity_at
            if connected and ws is not None and last_activity > 0 and (time.monotonic() - last_activity) > 45.0:
                try:
                    if market_session_status().get("is_open"):
                        log.warning("Upstox WebSocket silent for >45s during open session; cycling connection")
                        ws.close()
                except Exception:
                    log.exception("Upstox WebSocket watchdog check failed")
            if slots:
                try:
                    self._emit_summaries(slots)
                except Exception:
                    log.exception("Snapshot emit loop failed")
                finally:
                    self.last_emit = time.monotonic()

    def _ai_loop(self):
        while True:
            snapshots = self._ai_queue.get()
            try:
                ensure_intelligence_runtime()
                session_open = market_session_status().get("is_open", False)
                event = daily_forecast_engine.on_market_update(snapshots, self.option_quote, market_open=session_open)
                if event and event.get("event") == "generated":
                    socketio.emit("daily_forecast_event", event.get("forecast"))
            except Exception:
                log.exception("Daily forecast market-update processing failed")

    def option_quote(self, expiry, strike, option_type, instrument_key=None):
        """Read an exact selected option contract from the existing WebSocket cache."""
        with self.lock:
            contract = None
            if instrument_key:
                candidate = self.metadata_by_key.get(instrument_key)
                if (candidate and "e1" in self.slot_by_key.get(instrument_key, ())
                        and str(candidate.get("expiry"))[:10] == str(expiry)[:10]
                        and abs(float(candidate.get("strike_price") or 0) - float(strike)) <= 0.001
                        and candidate.get("instrument_type") == option_type):
                    contract = candidate
            else:
                for row in self.contracts.get("e1", []):
                    if str(row.get("expiry"))[:10] != str(expiry)[:10]:
                        continue
                    if abs(float(row.get("strike_price") or 0) - float(strike)) > 0.001:
                        continue
                    if row.get("instrument_type") != option_type:
                        continue
                    contract = row
                    break
            if not contract:
                return None
            tick = self.ticks.get(contract.get("instrument_key"), {})
            ltp = tick.get("ltp")
            if ltp is None:
                return None
            last_trade_ms = tick.get("last_trade_time")
            stamp = None
            age = None
            if last_trade_ms:
                stamp_dt = datetime.fromtimestamp(float(last_trade_ms) / 1000.0, timezone.utc)
                stamp = stamp_dt.isoformat()
                age = max(0.0, (datetime.now(timezone.utc) - stamp_dt).total_seconds())
            return {"instrument_key": contract.get("instrument_key"), "ltp": float(ltp),
                    "timestamp_utc": stamp, "age_seconds": age}

    def _summary(self, slot):
        expiry = self.selection.get(slot, "")
        contracts = self.contracts.get(slot, [])
        strikes, strike_interval = self._strike_cache.get(slot, (None, None))
        if strikes is None:
            strikes = sorted({c["strike_price"] for c in contracts})
            strike_steps = [float(strikes[i]) - float(strikes[i - 1]) for i in range(1, len(strikes))
                            if float(strikes[i]) > float(strikes[i - 1])]
            strike_interval = min(strike_steps) if strike_steps else None
            self._strike_cache[slot] = (strikes, strike_interval)
        spot = self.spot.get("spot")
        call_oi = put_oi = call_inv = put_inv = 0.0
        call_oi_by_strike, put_oi_by_strike = {}, {}
        atm_strike = None
        atm_call_ltp = None
        atm_put_ltp = None
        min_dist = float("inf")
        ticks_count = 0
        for contract in contracts:
            tick = self.ticks.get(contract["instrument_key"], {})
            if "ltp" in tick:
                ticks_count += 1
            oi = float(tick.get("oi") or 0)
            ltp = float(tick.get("ltp") or 0)
            strike = contract["strike_price"]
            itype = contract["instrument_type"]
            if itype == "CE":
                call_oi += oi; call_inv += oi * ltp
                call_oi_by_strike[strike] = call_oi_by_strike.get(strike, 0.0) + oi
            else:
                put_oi += oi; put_inv += oi * ltp
                put_oi_by_strike[strike] = put_oi_by_strike.get(strike, 0.0) + oi
            if spot and strike > 0:
                dist = abs(strike - spot)
                if dist < min_dist or (dist == min_dist and (atm_strike is None or strike < atm_strike)):
                    min_dist = dist
                    atm_strike = strike
                    atm_call_ltp = ltp if itype == "CE" else None
                    atm_put_ltp = ltp if itype == "PE" else None
                elif strike == atm_strike:
                    if itype == "CE":
                        atm_call_ltp = ltp
                    else:
                        atm_put_ltp = ltp
        max_pain = None
        if strikes:
            n = len(strikes)
            call_pain = [0.0] * n
            cum_oi = cum_k_oi = 0.0
            for i, exp_strike in enumerate(strikes):
                call_pain[i] = exp_strike * cum_oi - cum_k_oi
                oi = call_oi_by_strike.get(exp_strike, 0.0)
                cum_oi += oi
                cum_k_oi += exp_strike * oi
            put_pain = [0.0] * n
            cum_oi = cum_k_oi = 0.0
            for i in range(n - 1, -1, -1):
                exp_strike = strikes[i]
                put_pain[i] = cum_k_oi - exp_strike * cum_oi
                oi = put_oi_by_strike.get(exp_strike, 0.0)
                cum_oi += oi
                cum_k_oi += exp_strike * oi
            min_pain = float("inf")
            for i, exp_strike in enumerate(strikes):
                pain = call_pain[i] + put_pain[i]
                if pain < min_pain:
                    min_pain, max_pain = pain, exp_strike
        total = call_inv + put_inv
        # Dashboard slot semantics are fixed: E1=current weekly, E2=current monthly, E3=next monthly.
        expiry_type = {"e1": "WEEKLY", "e2": "MONTHLY", "e3": "MONTHLY"}.get(slot)
        ltt = self.spot.get("last_trade_time")
        spot_stamp_utc = None
        spot_age = None
        if ltt:
            spot_dt = datetime.fromtimestamp(float(ltt) / 1000.0, timezone.utc)
            spot_stamp_utc = spot_dt.isoformat()
            spot_age = max(0.0, (datetime.now(timezone.utc) - spot_dt).total_seconds())
        return {
            "expiry": expiry, "expiry_type": expiry_type, "timestamp": datetime.now().astimezone().isoformat(),
            "spot": spot, "prev_close": self.spot.get("prev_close"),
            "spot_timestamp_utc": spot_stamp_utc,
            "spot_age_seconds": spot_age,
            "open": self.spot.get("open"), "high": self.spot.get("high"), "low": self.spot.get("low"),
            "nifty_change": self.spot.get("nifty_change"), "nifty_change_pct": self.spot.get("nifty_change_pct"),
            "pct_diff": ((call_inv - put_inv) / put_inv * 100.0) if put_inv > 0 else 0.0,
            "total_investment": total, "pcr": put_oi / call_oi if call_oi > 0 else 0.0,
            "max_pain": max_pain, "strike_interval": strike_interval,
            "atm_strike": atm_strike,
            "atm_call_ltp": atm_call_ltp if atm_strike is not None else None,
            "atm_put_ltp": atm_put_ltp if atm_strike is not None else None,
            "contracts_total": len(contracts), "contracts_with_ticks": ticks_count,
        }

    def _emit_summaries(self, slots):
        with self.lock:
            warming_up = (time.monotonic() - self._sub_started_at) < 2.5
            all_snapshots = {
                slot: self._summary(slot)
                for slot, expiry in self.selection.items()
                if expiry and self.contracts.get(slot)
            }
        data = {}
        for slot in slots:
            snap = all_snapshots.get(slot)
            if not snap:
                continue
            total = snap.get("contracts_total") or 0
            ticked = snap.get("contracts_with_ticks") or 0
            if warming_up and total > 0 and ticked < (total * 0.5):
                # Hold off briefly during initial burst so partial CE/PE arrival
                # does not produce an artificial pct_diff spike.
                with self.lock:
                    self._dirty_slots.add(slot)
                self._emit_event.set()
                continue
            data[slot] = snap
        if data:
            _evaluate_android_alarm_fallback(data)
            socketio.emit("chain_snapshot", {"data": data, "timestamp": datetime.now().astimezone().isoformat()})
        if all_snapshots and self._ai_started:
            try:
                while not self._ai_queue.empty():
                    try:
                        self._ai_queue.get_nowait()
                    except queue.Empty:
                        break
                self._ai_queue.put_nowait(all_snapshots)
            except queue.Full:
                pass

market_stream = UpstoxMarketStream()

# Intelligence persistence and its watcher are deliberately lazy: importing this
# module (including from Android's embedded Python launcher or test tooling) must
# not open databases, perform legacy cleanup, or start background threads.
_runtime_lock = threading.RLock()
intelligence_store = None
daily_forecast_engine = None
intelligence_collector = None
_daily_ai_market_close_watcher_started = False


def ensure_intelligence_runtime():
    """Initialize AI storage/engines on first application use, exactly once."""
    global intelligence_store, daily_forecast_engine, intelligence_collector
    with _runtime_lock:
        if intelligence_store is not None:
            return
        store = IntelligenceStore()
        # sqlite3's connection context manager commits/rolls back but does not
        # close the handle; closing() guarantees the legacy cleanup handle closes.
        from contextlib import closing
        with closing(sqlite3.connect(str(store.db_path))) as cleanup_conn:
            with cleanup_conn:
                for legacy_table in ("prediction_history", "prediction_models", "prediction_model_versions"):
                    cleanup_conn.execute(f"DROP TABLE IF EXISTS {legacy_table}")
        engine = DailyForecastEngine()
        collector = MinuteCollector(store, _intelligence_snapshot_provider)
        intelligence_store = store
        daily_forecast_engine = engine
        intelligence_collector = collector


def start_daily_ai_market_close_watcher():
    """Start the market-close watcher only after runtime initialization."""
    global _daily_ai_market_close_watcher_started
    ensure_intelligence_runtime()
    with _runtime_lock:
        if _daily_ai_market_close_watcher_started:
            return
        watcher = threading.Thread(
            target=_daily_ai_market_close_watcher,
            name="daily-ai-market-close-watcher",
            daemon=True,
        )
        watcher.start()
        _daily_ai_market_close_watcher_started = True


@app.before_request
def initialize_runtime_for_http_request():
    # Keep import side-effect-free while ensuring normal HTTP operation is ready.
    ensure_intelligence_runtime()
    start_daily_ai_market_close_watcher()


def _live_market_snapshots():
    if not market_stream.connected:
        return {}
    with market_stream.lock:
        return {slot: market_stream._summary(slot)
                for slot, expiry in market_stream.selection.items()
                if expiry and market_stream.contracts.get(slot)}


def _latest_market_snapshots():
    live = _live_market_snapshots()
    if live and all(live.get(slot) for slot in ("e1", "e2", "e3")):
        return live
    latest = {}
    for slot in ("e1", "e2", "e3"):
        rows = intelligence_store.recent(limit=1, slot=slot)
        if rows:
            latest[slot] = rows[0].get("data") or {}
    return latest


def _intelligence_snapshot_provider():
    # Read the same in-memory calculations already used by chain_snapshot.
    # This function never makes another broker request or changes subscriptions.
    if not market_stream.connected:
        return {}
    with market_stream.lock:
        return {
            slot: market_stream._summary(slot)
            for slot, expiry in market_stream.selection.items()
            if expiry and market_stream.contracts.get(slot)
        }


def _daily_ai_market_close_watcher():
    """Expire a still-active forecast at market close without broker polling."""
    while True:
        try:
            if not market_session_status().get("is_open"):
                snapshots = _latest_market_snapshots()
                if snapshots:
                    daily_forecast_engine.on_market_update(snapshots, market_stream.option_quote, market_open=False)
        except Exception:
            log.exception("Daily AI market-close watcher failed")
        time.sleep(30)


@socketio.on("connect")
def browser_connected():
    if market_stream.connected:
        emit("connection_status", {"status": "connected", "source": "upstox", "message": f"Live feed connected · {len(market_stream.active_keys)} instruments"})
    else:
        emit("connection_status", {"status": "waiting", "source": "dashboard", "message": "Dashboard connected; waiting for expiry selection"})


@socketio.on("set_expiries")
def browser_set_expiries(message):
    ensure_intelligence_runtime()
    start_daily_ai_market_close_watcher()
    market_stream.set_expiries((message or {}).get("expiries") or {})
    if any(market_stream.selection.values()):
        intelligence_collector.start()
    emit("subscription_ack", {"expiries": market_stream.selection})


if __name__ == "__main__":
    ensure_intelligence_runtime()
    start_daily_ai_market_close_watcher()
    # Prime the public instrument master once. This is a static asset download, not an Upstox API call.
    try:
        count = instrument_master.load()
        log.info("Loaded %d rows from Upstox public NSE instrument master", count)
    except Exception:
        log.exception("Instrument master unavailable at startup; it will retry when needed")
    socketio.run(app, host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", "50001")), debug=False, allow_unsafe_werkzeug=True)
