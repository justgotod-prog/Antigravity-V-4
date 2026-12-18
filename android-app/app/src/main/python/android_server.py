
"""Embedded loopback backend for the Android app."""

from __future__ import annotations

import os
import threading
import time
import urllib.request
import urllib.error
from pathlib import Path

_server_thread = None
_server_lock = threading.Lock()
_server_error = ""

HOST = "127.0.0.1"
PORT = 50001
TIMEZONE = "Asia/Kolkata"

STARTUP_TIMEOUT = 30
HEALTH_CHECK_INTERVAL = 0.5


def configure_timezone():
    """
    Configure Python time-zone data before importing the Flask app.
    Android may not provide the usual Linux zoneinfo database.
    """

    os.environ["TZ"] = TIMEZONE

    # Force Python zoneinfo to use the installed tzdata package.
    os.environ["PYTHONTZPATH"] = ""

    from zoneinfo import ZoneInfo, reset_tzpath

    reset_tzpath()

    # Verify that the required time zone is available.
    india_timezone = ZoneInfo(TIMEZONE)

    # Set the process-local time zone where supported.
    if hasattr(time, "tzset"):
        time.tzset()

    return india_timezone


def set_access_token(token: str) -> bool:
    """Update the Upstox token in the embedded Python backend."""

    value = (token or "").strip()
    os.environ["UPSTOX_ACCESS_TOKEN"] = value

    try:
        import sys
        app_mod = sys.modules.get("app")
        if app_mod is not None and hasattr(app_mod, "market_stream"):
            app_mod.market_stream.wake_reconnect(force_close=True)
    except Exception:
        pass

    return bool(value)


def server_health_check() -> bool:
    """Check whether the Flask health endpoint responds."""

    url = f"http://{HOST}:{PORT}/api/status"

    try:
        request = urllib.request.Request(
            url,
            headers={"Connection": "close"}
        )

        with urllib.request.urlopen(request, timeout=2) as response:
            return response.status == 200

    except Exception:
        return False


def start_server(files_dir: str, access_token: str = "") -> str:
    """
    Start Flask-SocketIO on the Android loopback interface.
    Wait until the health endpoint responds successfully.
    """

    global _server_thread, _server_error

    try:
        # Configure time zone BEFORE importing the Flask application.
        configure_timezone()

    except Exception as exc:
        return (
            "error: Time zone initialization failed: "
            + repr(exc)
        )

    with _server_lock:

        data_dir = Path(files_dir) / "nifty-data"
        data_dir.mkdir(parents=True, exist_ok=True)

        os.environ["NIFTY_DATA_DIR"] = str(data_dir)
        os.environ["NIFTY_INTELLIGENCE_DIR"] = str(data_dir / "intelligence")
        os.environ["NIFTY_DAILY_AI_DIR"] = str(data_dir / "daily-ai")
        (data_dir / "intelligence").mkdir(parents=True, exist_ok=True)
        (data_dir / "daily-ai").mkdir(parents=True, exist_ok=True)
        os.environ["UPSTOX_ACCESS_TOKEN"] = (
            access_token or ""
        ).strip()

        os.environ["HOST"] = HOST
        os.environ["PORT"] = str(PORT)

        # Start the server only once.
        if _server_thread is None or not _server_thread.is_alive():

            _server_error = ""

            try:
                from app import app, socketio

            except Exception as exc:
                _server_error = repr(exc)

                return (
                    "error: Flask application import failed: "
                    + _server_error
                )

            def serve():
                global _server_error

                try:
                    socketio.run(
                        app,
                        host=HOST,
                        port=PORT,
                        debug=False,
                        use_reloader=False,
                        allow_unsafe_werkzeug=True,
                    )

                except Exception as exc:
                    _server_error = repr(exc)

            _server_thread = threading.Thread(
                target=serve,
                name="NiftyLocalBackend",
                daemon=True
            )

            _server_thread.start()

    # Wait for the actual Flask health endpoint.
    deadline = time.monotonic() + STARTUP_TIMEOUT

    while time.monotonic() < deadline:

        if _server_error:
            return "error: Flask server failed: " + _server_error

        if _server_thread is None or not _server_thread.is_alive():
            return "error: Flask server thread stopped unexpectedly"

        if server_health_check():
            return "ready"

        time.sleep(HEALTH_CHECK_INTERVAL)

    if _server_error:
        return "error: " + _server_error

    return (
        "error: Flask health check timed out. "
        "The endpoint "
        f"http://{HOST}:{PORT}/api/status "
        "did not return HTTP 200."
    )


def startup_status() -> str:
    """Return the current backend startup status."""

    if _server_error:
        return "error: " + _server_error

    if server_health_check():
        return "ready"

    if _server_thread and _server_thread.is_alive():
        return "starting"

    return "stopped"
