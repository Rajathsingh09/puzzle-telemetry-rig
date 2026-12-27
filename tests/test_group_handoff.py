import importlib.util
import sys
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch


SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
spec = importlib.util.spec_from_file_location("handoff_dashboard", SRC / "tools/live_dashboard.py")
dashboard = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"gpiozero": Mock()}):
    spec.loader.exec_module(dashboard)


class NoopThread:
    def __init__(self, *args, **kwargs):
        pass

    def start(self):
        pass


def test_group_session_records_handoff_and_completed_attempts():
    camera, verifier, journal = Mock(), Mock(), Mock()
    approach = dashboard.ApproachTracker({"approach_cm": 80, "approach_hold_s": 1, "approach_reset_s": 10})
    journal.begin.return_value = "test_0001"
    started_at = datetime(2026, 10, 28, 12, 0, 0)
    first_distances = {"sensor1_cm": 70.0, "sensor2_cm": 90.0, "mean_nearest_cm": 72.0,
                       "median_nearest_cm": 71.0, "samples": 8}
    second_distances = {"sensor1_cm": 80.0, "sensor2_cm": 60.0, "mean_nearest_cm": 63.0,
                        "median_nearest_cm": 62.0, "samples": 9}

    with patch.object(dashboard.threading, "Thread", NoopThread):
        session = dashboard.StopwatchSession(camera, verifier, journal, approach, 600)
    session._check_frame = Mock(return_value={"state": "incomplete", "candidates": 4})
    session._validate_start(started_at, 100.0, b"frame", None, first_distances)
    assert session.status()["attempt_number"] == 1
    assert session.status()["session_id"] == "test_0001"

    with patch.object(dashboard.time, "monotonic", return_value=130.0):
        session.on_handoff(second_distances)
    assert session.status()["attempt_number"] == 2
    assert journal.append_attempt.call_args.args[0]["end_reason"] == "handoff"
    assert journal.append_attempt.call_args.args[0]["attempt_time_s"] == "30.0"

    session._check_frame = Mock(return_value={"state": "complete", "shape_score": 0.02, "area_ratio": 1.0})
    session._state = "verifying_stop"
    with patch.object(dashboard.time, "monotonic", return_value=170.0):
        session._verify_stop(70.0, b"frame", session._session_id)

    outcome, final_attempt = journal.finish.call_args.args
    assert final_attempt["end_reason"] == "completed"
    assert final_attempt["attempt_number"] == 2
    assert final_attempt["attempt_time_s"] == "40.0"
    assert outcome["session_id"] == "test_0001"
    assert outcome["completed"] == "yes"
    assert session.status()["state"] == "complete"


def test_two_second_release_routes_to_handoff_not_short_press():
    monitor = dashboard.HardwareMonitor.__new__(dashboard.HardwareMonitor)
    monitor._lock = threading.Lock()
    monitor._events = deque(maxlen=5)
    monitor._pressed_at = None
    monitor._handoff_hold_s = 2.0
    monitor._on_switch_press = Mock()
    monitor._on_handoff = Mock()
    monitor._can_handoff = Mock(return_value=True)
    monitor._distance_samples = deque()
    monitor._readings = {"Sensor 1": 70.0, "Sensor 2": 65.0}
    monitor._pre_start_window_s = 5

    with patch.object(dashboard.time, "monotonic", side_effect=[10.0, 12.1]):
        monitor._handle_switch_press()
        monitor._handle_switch_release()

    monitor._on_handoff.assert_called_once()
    monitor._on_switch_press.assert_not_called()
    assert any("HANDOFF" in event for event in monitor._events)


def test_short_release_keeps_normal_start_stop_action():
    monitor = dashboard.HardwareMonitor.__new__(dashboard.HardwareMonitor)
    monitor._lock = threading.Lock()
    monitor._events = deque(maxlen=5)
    monitor._pressed_at = None
    monitor._handoff_hold_s = 2.0
    monitor._on_switch_press = Mock()
    monitor._on_handoff = Mock()
    monitor._can_handoff = Mock(return_value=True)
    monitor._distance_samples = deque()
    monitor._readings = {"Sensor 1": 70.0, "Sensor 2": None}
    monitor._pre_start_window_s = 5

    with patch.object(dashboard.time, "monotonic", side_effect=[20.0, 20.3]):
        monitor._handle_switch_press()
        monitor._handle_switch_release()

    monitor._on_switch_press.assert_called_once()
    monitor._on_handoff.assert_not_called()
