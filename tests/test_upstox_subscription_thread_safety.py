import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB_APP = ROOT / "app.py"
ANDROID_APP = ROOT / "android-app/app/src/main/python/app.py"


def _functions(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "UpstoxMarketStream")
    return {node.name: ast.get_source_segment(path.read_text(encoding="utf-8"), node) for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def test_web_and_android_stream_implementations_stay_in_sync():
    assert WEB_APP.read_bytes() == ANDROID_APP.read_bytes()


def test_socket_state_reads_and_send_are_protected_by_lock():
    funcs = _functions(WEB_APP)
    send = funcs["_send"]
    assert "with self.lock:" in send
    assert "return self._send_locked" in send


def test_subscription_delta_updates_only_after_successful_send():
    funcs = _functions(WEB_APP)
    delta = funcs["_apply_subscription_delta"]
    assert "with self.lock:" in delta
    assert 'if removed and self._send_locked("unsub", removed):' in delta
    assert 'if added and self._send_locked("sub", added):' in delta
    assert "self.active_keys.difference_update(removed)" in delta
    assert "self.active_keys.update(added)" in delta
    assert "self.active_keys = desired" not in delta


def test_new_connection_marks_keys_active_only_after_subscribe_succeeds():
    on_open = _functions(WEB_APP)["_on_open"]
    assert "self.active_keys.clear()" in on_open
    assert "self._apply_subscription_delta()" in on_open
    assert "self.active_keys = keys" not in on_open


def test_send_locked_reports_failure_without_claiming_success():
    send_locked = _functions(WEB_APP)["_send_locked"]
    assert "return False" in send_locked
    assert "return True" in send_locked
    assert "except Exception:" in send_locked
    assert "log.exception(\"Subscription update send failed\")" in send_locked
