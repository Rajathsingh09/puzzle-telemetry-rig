import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch


SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
spec = importlib.util.spec_from_file_location("approach_dashboard", SRC / "tools/live_dashboard.py")
dashboard = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"gpiozero": Mock()}):
    spec.loader.exec_module(dashboard)


def settings():
    return {
        "approach_cm": 80,
        "approach_hold_s": 1.0,
        "approach_reset_s": 10.0,
    }


def create_approach(tracker, first, second):
    with patch.object(dashboard.time, "monotonic", side_effect=[0.0, 1.1]):
        tracker.update(first)
        tracker.update(second)


def test_either_sensor_starts_one_fused_engaged_approach():
    logger = Mock()
    tracker = dashboard.ApproachTracker(settings(), logger)
    create_approach(
        tracker,
        {"Sensor 1": 55.0, "Sensor 2": None},
        {"Sensor 1": 52.0, "Sensor 2": 61.0},
    )

    approach = tracker.snapshot()
    assert approach["sensors"] == ["Sensor 1", "Sensor 2"]
    tracker.consume(
        approach["id"], datetime(2026, 10, 30, 12, 0, 4), 4.0, "session_1",
        {"sensor1_cm": 50.0, "sensor2_cm": 60.0, "mean_nearest_cm": 53.0,
         "median_nearest_cm": 52.0, "samples": 8},
    )

    logger.append.assert_called_once()
    row = logger.append.call_args.args[0]
    assert row["outcome"] == "engaged"
    assert row["session_id"] == "session_1"
    assert row["sensors"] == "Sensor 1|Sensor 2"
    assert row["approach_to_engagement_s"] == "4.0"
    assert row["start_sensor1_cm"] == "50.0"


def test_clear_zone_records_one_non_engaged_pass_by():
    logger = Mock()
    tracker = dashboard.ApproachTracker(settings(), logger)
    create_approach(
        tracker,
        {"Sensor 1": None, "Sensor 2": 64.0},
        {"Sensor 1": None, "Sensor 2": 60.0},
    )

    with patch.object(dashboard.time, "monotonic", side_effect=[2.0, 12.1]):
        tracker.update({"Sensor 1": None, "Sensor 2": None})
        tracker.update({"Sensor 1": None, "Sensor 2": None})

    logger.append.assert_called_once()
    row = logger.append.call_args.args[0]
    assert row["outcome"] == "pass_by"
    assert row["session_id"] == ""
    assert row["sensors"] == "Sensor 2"
    assert row["presence_s"] == "1.1"
    assert tracker.snapshot() is None


def test_engaged_presence_must_clear_before_next_approach():
    logger = Mock()
    tracker = dashboard.ApproachTracker(settings(), logger)
    create_approach(
        tracker,
        {"Sensor 1": 50.0, "Sensor 2": None},
        {"Sensor 1": 48.0, "Sensor 2": None},
    )
    approach = tracker.snapshot()
    tracker.consume(approach["id"], datetime.now(), 2.0, "session_1")

    with patch.object(dashboard.time, "monotonic", side_effect=[3.0, 14.0, 25.0, 26.1]):
        tracker.update({"Sensor 1": 45.0, "Sensor 2": None})
        tracker.update({"Sensor 1": None, "Sensor 2": None})
        tracker.update({"Sensor 1": 44.0, "Sensor 2": None})
        tracker.update({"Sensor 1": 43.0, "Sensor 2": None})

    assert tracker.snapshot() is not None
    assert logger.append.call_count == 1
