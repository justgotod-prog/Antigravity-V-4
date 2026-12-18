from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def test_android_flask_template_exists_and_matches_dashboard():
    canonical = (ROOT / "index.html").read_bytes()
    template = ROOT / "android-app/app/src/main/python/templates/index.html"
    assert template.is_file(), "Android Flask render_template('index.html') needs its own template"
    assert template.read_bytes() == canonical


def test_all_dashboard_copies_are_in_sync():
    canonical = (ROOT / "index.html").read_bytes()
    copies = [
        ROOT / "templates/index.html",
        ROOT / "web-app/templates/index.html",
        ROOT / "android-app/app/src/main/assets/index.html",
        ROOT / "android-app/app/src/main/python/templates/index.html",
    ]
    for path in copies:
        assert path.is_file(), f"Missing dashboard copy: {path}"
        assert path.read_bytes() == canonical, f"Dashboard mismatch: {path}"


def test_card_resize_handler_is_present_and_wired():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    required = [
        'id="chartLiveStats"',
        'id="slotCardResizeModeToggle"',
        "function toggleSlotCardResizeMode()",
        "function applySlotCardSizes()",
        "host.addEventListener('pointerdown'",
        "document.addEventListener('pointermove'",
        "document.addEventListener('pointerup'",
        "document.addEventListener('pointercancel'",
        "applySlotCardSizes();",
        "data-resize-edge",
        "touch-action: none",
    ]
    for token in required:
        assert token in html, f"Resize handler check failed: missing {token}"
    assert re.search(r"function\s+applySlotCardSizes\s*\(\)[\s\S]*?host\.addEventListener\('pointerdown'", html)


def test_daily_ai_replaces_legacy_horizon_controls_everywhere():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'id="dailyTargetPoints"' in html
    assert 'GENERATE FORECAST' in html
    assert 'CLOSE FORECAST' in html
    assert 'STOP ALARM' in html
    for legacy in ("aiDir20", "aiDir30", "aiDir60", "aiAcc20", "aiTrain20", "/api/ai/train", "/api/ai/predict"):
        assert legacy not in html
    assert (ROOT / "intelligence/daily_forecasts.py").is_file()
    assert not (ROOT / "intelligence/predictions.py").exists()
    assert (ROOT / "android-app/app/src/main/python/intelligence/daily_forecasts.py").read_bytes() == (ROOT / "intelligence/daily_forecasts.py").read_bytes()
    assert (ROOT / "android-app/app/src/main/python/app.py").read_bytes() == (ROOT / "app.py").read_bytes()


def test_alarm_history_supports_side_filter_only_everywhere():
    html = (ROOT / "index.html").read_text(encoding="utf-8")
    assert 'histParameterFilter' not in html
    assert 'getAlarmParameter' not in html
    assert '<th>Parameter</th>' not in html
    for token in (
        'id="histSideFilter"',
        'Filter by side',
        'function syncAlarmSideFilterOptions()',
        'placeholder="Search side or expiry (e.g. E1)"',
        "side.indexOf(sideFilter) !== -1",
        "['E1', 'E2', 'E3']",
        'getFilteredAlarmHistory().forEach(function(e)',
    ):
        assert token in html, f"Alarm History filter check failed: missing {token}"
    copies = [
        ROOT / "templates/index.html",
        ROOT / "web-app/templates/index.html",
        ROOT / "android-app/app/src/main/assets/index.html",
        ROOT / "android-app/app/src/main/python/templates/index.html",
    ]
    for path in copies:
        assert path.read_bytes() == (ROOT / "index.html").read_bytes()
