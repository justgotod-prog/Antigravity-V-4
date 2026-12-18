import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
APP_COPIES = [ROOT / "app.py", ROOT / "android-app/app/src/main/python/app.py"]


def _top_level_nodes(source):
    tree = ast.parse(source)
    return [node for node in tree.body if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))]


def test_intelligence_runtime_is_lazy_and_watcher_is_not_started_at_import():
    for path in APP_COPIES:
        source = path.read_text(encoding="utf-8")
        top_level = _top_level_nodes(source)
        top_level_text = "\n".join(ast.unparse(node) for node in top_level)
        assert "IntelligenceStore()" not in top_level_text
        assert "DailyForecastEngine()" not in top_level_text
        assert "sqlite3.connect" not in top_level_text
        assert "daily-ai-market-close-watcher" not in top_level_text

        tree = ast.parse(source)
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        assert "ensure_intelligence_runtime" in functions
        assert "start_daily_ai_market_close_watcher" in functions
        runtime_source = ast.unparse(functions["ensure_intelligence_runtime"])
        assert "IntelligenceStore()" in runtime_source
        assert "DailyForecastEngine()" in runtime_source
        assert "closing(sqlite3.connect" in runtime_source
        watcher_source = ast.unparse(functions["start_daily_ai_market_close_watcher"])
        assert "watcher.start()" in watcher_source
        assert "_daily_ai_market_close_watcher_started" in watcher_source


def test_web_and_android_app_copies_are_identical():
    assert APP_COPIES[0].read_bytes() == APP_COPIES[1].read_bytes()


def test_import_does_not_create_intelligence_databases_or_watcher_thread(tmp_path):
    import os
    import subprocess
    import sys
    import importlib.util
    import pytest

    if importlib.util.find_spec("flask") is None:
        pytest.skip("Flask is not installed in this test environment")

    env = os.environ.copy()
    env["NIFTY_DATA_DIR"] = str(tmp_path / "app-data")
    env["NIFTY_INTELLIGENCE_DIR"] = str(tmp_path / "intelligence")
    env["NIFTY_DAILY_AI_DIR"] = str(tmp_path / "daily-ai")
    env["PYTHONPATH"] = str(ROOT)
    script = r'''
import threading
import app
assert app.intelligence_store is None
assert app.daily_forecast_engine is None
assert app.intelligence_collector is None
assert not any(t.name == "daily-ai-market-close-watcher" for t in threading.enumerate())
'''
    subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, check=True, timeout=30)
    assert not (tmp_path / "intelligence").exists()
    assert not (tmp_path / "daily-ai").exists()
