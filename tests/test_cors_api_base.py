from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_COPIES = [ROOT / "app.py", ROOT / "android-app/app/src/main/python/app.py"]
DASHBOARD_COPIES = [
    ROOT / "index.html",
    ROOT / "templates/index.html",
    ROOT / "web-app/templates/index.html",
    ROOT / "android-app/app/src/main/python/templates/index.html",
    ROOT / "android-app/app/src/main/assets/index.html",
]

def test_local_webview_cors_allows_post_and_preflight_methods():
    for path in APP_COPIES:
        source = path.read_text(encoding="utf-8")
        assert 'response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"' in source
        assert 'response.headers["Access-Control-Allow-Origin"] = origin' in source
        assert 'os.environ.get("CORS_ORIGINS", "")' in source
        assert 'cors_allowed_origins=_CORS_ALLOWED_ORIGINS' in source
        assert 'response.headers["Access-Control-Allow-Origin"] = "*"' not in source
        assert 'response.headers["Access-Control-Allow-Headers"] = "Content-Type"' in source

def test_all_daily_ai_fetches_use_configured_api_base():
    required = (
        "'/api/ai/forecast'",
        "'/api/ai/config'",
        "'/api/ai/close'",
        "'/api/ai/status'",
        "'/api/ai/forecasts?limit=100'",
    )
    for path in DASHBOARD_COPIES:
        source = path.read_text(encoding="utf-8")
        for endpoint in required:
            assert f"fetch(NIFTY_API_BASE + {endpoint}" in source, (path, endpoint)
        assert "fetch('/api/ai/" not in source

def test_web_and_android_runtime_copies_are_synchronized():
    assert APP_COPIES[0].read_bytes() == APP_COPIES[1].read_bytes()
    canonical = DASHBOARD_COPIES[0].read_bytes()
    for path in DASHBOARD_COPIES[1:]:
        assert path.read_bytes() == canonical


def test_http_cors_allows_only_configured_local_origins():
    import pytest
    pytest.importorskip("flask")
    pytest.importorskip("flask_socketio")
    import app as backend

    from flask import make_response

    def cors_headers(origin):
        with backend.app.test_request_context("/", headers={"Origin": origin}):
            response = make_response("")
            return backend.add_local_webview_cors(response).headers

    allowed = cors_headers("http://127.0.0.1:50001")
    assert allowed.get("Access-Control-Allow-Origin") == "http://127.0.0.1:50001"
    assert allowed.get("Access-Control-Allow-Methods") == "GET, POST, OPTIONS"
    assert "Origin" in allowed.get("Vary", "")

    # Opaque/null origins can be created by hostile sandboxed frames, so they
    # are intentionally not in the default allowlist. Android loads via loopback.
    opaque_origin = cors_headers("null")
    assert opaque_origin.get("Access-Control-Allow-Origin") is None

    rejected = cors_headers("https://untrusted.example")
    assert rejected.get("Access-Control-Allow-Origin") is None
