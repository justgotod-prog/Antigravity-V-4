import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
try:
    import app as backend
except ModuleNotFoundError as exc:
    if exc.name not in {"flask", "flask_socketio", "requests", "websocket", "google"}:
        raise
    backend = None


def reset_bridge_state():
    if backend is None:
        pytest.skip("Flask/runtime dependencies are not installed in this test environment")
    with backend._android_bridge_lock:
        backend._android_alarm_config = {"slots": {}}
        backend._android_service_metrics = {}
        backend._android_alarm_event_id = 0
        backend._android_alarm_event = None
        backend._android_alarm_active = False
        backend._android_alarm_acknowledged = False
        backend._android_alarm_signature = None


def test_alarm_config_json_is_exposed_and_normalized():
    reset_bridge_state()
    result = backend.set_alarm_config_json(json.dumps({
        "slots": {
            "e1": {"expiry": "2026-12-17", "enabled": True, "upper": "35.5", "lower": "-20"},
            "e2": {"enabled": False, "upper": None},
        }
    }))
    assert result["slots"]["e1"]["upper"] == 35.5
    assert result["slots"]["e1"]["lower"] == -20.0
    assert result["slots"]["e1"]["enabled"] is True
    assert result["slots"]["e2"]["upper"] is None


def test_android_alarm_state_endpoint_reports_new_alarm_and_acknowledges():
    reset_bridge_state()
    client = backend.app.test_client()

    response = client.get("/api/alarm-state")
    assert response.status_code == 200
    assert response.get_json() == {"active": False, "event": None, "config": {"slots": {}}}

    backend.set_service_metrics_json(json.dumps({
        "spot": "25450.25", "alarmActive": True, "reason": "E1 UPPER breached", "slots": []
    }))
    state = client.get("/api/alarm-state").get_json()
    assert state["active"] is True
    assert state["event"]["id"] == 1
    assert state["event"]["message"] == "E1 UPPER breached"
    assert state["event"]["spot"] == "25450.25"

    ack = client.post("/api/alarm-ack", json={})
    assert ack.status_code == 200
    assert ack.get_json()["acknowledged"] is True
    assert client.get("/api/alarm-state").get_json()["active"] is False

    # A repeated active push cannot immediately restart an acknowledged alarm.
    backend.set_service_metrics_json(json.dumps({"alarmActive": True, "reason": "E1 UPPER breached"}))
    assert client.get("/api/alarm-state").get_json()["active"] is False

    # Once the dashboard clears the alarm, a later event can be delivered.
    backend.set_service_metrics_json(json.dumps({"alarmActive": False}))
    backend.set_service_metrics_json(json.dumps({"alarmActive": True, "reason": "E2 LOWER breached"}))
    state = client.get("/api/alarm-state").get_json()
    assert state["active"] is True
    assert state["event"]["id"] == 2
    assert state["event"]["message"] == "E2 LOWER breached"


def test_service_metrics_endpoint_returns_latest_bridge_payload():
    reset_bridge_state()
    client = backend.app.test_client()
    backend.set_service_metrics_json(json.dumps({"spot": "25400", "alarmActive": False}))
    response = client.get("/api/service-metrics")
    assert response.status_code == 200
    assert response.get_json()["metrics"]["spot"] == "25400"


def test_invalid_alarm_json_is_rejected():
    reset_bridge_state()
    try:
        backend.set_alarm_config_json("not-json")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid alarm JSON should raise ValueError")


def test_android_alarm_routes_and_bridge_functions_are_defined_in_both_python_apps():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    android_source = (ROOT / "android-app/app/src/main/python/app.py").read_text(encoding="utf-8")
    for token in (
        '"/api/alarm-state"', '"/api/alarm-ack"', '"/api/service-metrics"',
        'def set_alarm_config_json(', 'def set_service_metrics_json(',
    ):
        assert token in source
    assert android_source == source


def test_android_java_bridge_exposes_both_missing_methods():
    activity = (ROOT / "android-app/app/src/main/java/com/example/niftylive/MainActivity.java").read_text(encoding="utf-8")
    backend_java = (ROOT / "android-app/app/src/main/java/com/example/niftylive/PythonBackend.java").read_text(encoding="utf-8")
    assert "public void updateServiceMetrics(String json)" in activity
    assert "public void updateAlarmConfig(String json)" in activity
    assert 'callAttr("set_service_metrics_json"' in backend_java
    assert "set_alarm_config_json" in backend_java


def test_save_access_token_failure_toast_is_dispatched_to_ui_thread():
    activity = (ROOT / "android-app/app/src/main/java/com/example/niftylive/MainActivity.java").read_text(encoding="utf-8")
    start = activity.index("public void saveAccessToken(String token)")
    end = activity.index("\n        }", start)
    method = activity[start:end]
    assert "runOnUiThread(() -> Toast.makeText(" in method
    assert "Toast.makeText(MainActivity.this" not in method
    assert "Could not securely save token. Token was not stored." in method


def test_live_monitor_service_destroy_stops_tone_before_teardown():
    service = (ROOT / "android-app/app/src/main/java/com/example/niftylive/LiveMonitorService.java").read_text(encoding="utf-8")
    start = service.index("@Override public void onDestroy()")
    end = service.index("@Override public IBinder onBind", start)
    method = service[start:end]
    assert "stopToneOnly();" in method
    assert method.index("stopToneOnly();") < method.index("monitor.shutdownNow()")
    assert method.index("stopToneOnly();") < method.index("wakeLock.release()")
    assert "toneHandler.removeCallbacks(beeper)" in service
    assert "tone.stopTone(); tone.release(); tone = null;" in service
