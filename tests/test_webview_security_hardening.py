from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dashboard_has_no_external_socket_io_cdn_dependency():
    dashboards = [
        ROOT / "index.html",
        ROOT / "templates/index.html",
        ROOT / "web-app/templates/index.html",
        ROOT / "android-app/app/src/main/assets/index.html",
        ROOT / "android-app/app/src/main/python/templates/index.html",
    ]
    for path in dashboards:
        source = path.read_text(encoding="utf-8")
        assert "cdn.socket.io" not in source
        assert "nifty-socketio-fallback.js" in source


def test_local_socket_client_is_bundled_in_both_runtime_roots():
    web = ROOT / "static/nifty-socketio-fallback.js"
    android = ROOT / "android-app/app/src/main/python/static/nifty-socketio-fallback.js"
    assert web.is_file() and android.is_file()
    assert web.read_bytes() == android.read_bytes()
    source = web.read_text(encoding="utf-8")
    for feature in ("new WebSocket", "EIO=4&transport=websocket", "fire('connect')", "fire(data[0], data[1])"):
        assert feature in source


def test_webview_disables_unneeded_file_content_and_mixed_access():
    source = (ROOT / "android-app/app/src/main/java/com/example/niftylive/MainActivity.java").read_text(encoding="utf-8")
    assert "ws.setAllowFileAccess(false)" in source
    assert "ws.setAllowContentAccess(false)" in source
    assert "WebSettings.MIXED_CONTENT_NEVER_ALLOW" in source
    assert "WebSettings.MIXED_CONTENT_ALWAYS_ALLOW" not in source


def test_webview_restricts_navigation_to_loopback_backend():
    source = (ROOT / "android-app/app/src/main/java/com/example/niftylive/MainActivity.java").read_text(encoding="utf-8")
    assert '"127.0.0.1".equalsIgnoreCase(uri.getHost())' in source
    assert "uri.getPort() == 50001" in source
    assert "shouldOverrideUrlLoading" in source


def test_javascript_bridge_does_not_expose_access_token_getter():
    source = (ROOT / "android-app/app/src/main/java/com/example/niftylive/MainActivity.java").read_text(encoding="utf-8")
    assert "getAccessToken()" not in source


def test_flask_secret_fallback_is_cryptographically_random_not_hardcoded():
    for path in (ROOT / "app.py", ROOT / "android-app/app/src/main/python/app.py"):
        source = path.read_text(encoding="utf-8")
        assert "import secrets" in source
        assert 'os.environ.get("FLASK_SECRET_KEY") or secrets.token_urlsafe(32)' in source
        assert "replace-this-secret" not in source


def test_flask_responses_apply_local_only_content_security_policy():
    for path in (ROOT / "app.py", ROOT / "android-app/app/src/main/python/app.py"):
        source = path.read_text(encoding="utf-8")
        assert "Content-Security-Policy" in source
        assert "frame-src 'none'" in source
        assert "object-src 'none'" in source
        assert "X-Content-Type-Options" in source


def test_parity_and_sync_scripts_cover_local_socket_client():
    parity = (ROOT / "android-app/verify-dashboard-parity.sh").read_text(encoding="utf-8")
    sync = (ROOT / "android-app/sync-android-sources.sh").read_text(encoding="utf-8")
    assert "static/nifty-socketio-fallback.js" in parity
    assert '"$ANDROID_PY/static/nifty-socketio-fallback.js"' in sync
