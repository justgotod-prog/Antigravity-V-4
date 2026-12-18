from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DASHBOARDS = [
    ROOT / "index.html",
    ROOT / "templates" / "index.html",
    ROOT / "web-app" / "templates" / "index.html",
    ROOT / "android-app" / "app" / "src" / "main" / "assets" / "index.html",
    ROOT / "android-app" / "app" / "src" / "main" / "python" / "templates" / "index.html",
]

def test_alarm_history_side_filter_supports_expiry_substring_search():
    for path in DASHBOARDS:
        source = path.read_text(encoding="utf-8")
        assert 'placeholder="Search side or expiry (e.g. E1)"' in source
        assert "side.indexOf(sideFilter) !== -1" in source
        assert "E1 UPPER" not in source or "expiry-only search" in source

def test_all_dashboard_copies_are_identical():
    contents = [path.read_bytes() for path in DASHBOARDS]
    assert all(content == contents[0] for content in contents[1:])
