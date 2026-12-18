import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_COPIES = [ROOT / "app.py", ROOT / "android-app/app/src/main/python/app.py"]


def test_each_backend_module_has_one_shared_market_stream_instance():
    for path in APP_COPIES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assignments = []
        for node in tree.body:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
            if any(isinstance(target, ast.Name) and target.id == "market_stream" for target in targets):
                assignments.append(node)
        assert len(assignments) == 1
        value = assignments[0].value
        assert isinstance(value, ast.Call)
        assert isinstance(value.func, ast.Name) and value.func.id == "UpstoxMarketStream"


def test_expiry_requests_cannot_start_a_second_upstox_worker_per_backend():
    for path in APP_COPIES:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "UpstoxMarketStream")
        set_expiries = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "set_expiries")
        body = ast.unparse(set_expiries)
        assert "if not self.worker_started" in body
        assert "self.worker_started = True" in body
        assert 'upstox-v3-stream' in body


def test_browser_tabs_use_backend_socketio_and_backend_broadcasts_snapshots():
    for path in APP_COPIES:
        source = path.read_text(encoding="utf-8")
        assert '@socketio.on("connect")' in source
        assert '@socketio.on("set_expiries")' in source
        assert 'socketio.emit("chain_snapshot"' in source
