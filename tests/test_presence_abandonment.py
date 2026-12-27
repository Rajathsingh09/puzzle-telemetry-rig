"""Session boundaries, faults and recorded times for the visitor-leaves rule."""

import csv
import importlib.util
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
import cv2  # Load native bindings before patch.dict restores the module registry.

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
spec = importlib.util.spec_from_file_location("presence_dashboard", SRC / "tools/live_dashboard.py")
dashboard = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {"gpiozero": Mock()}):
    spec.loader.exec_module(dashboard)


@pytest.fixture
def rig(tmp_path, monkeypatch):
    clock = Mock(return_value=100.0)
    monkeypatch.setattr(dashboard.time, "monotonic", clock)
    journal = dashboard.SessionJournal(tmp_path)
    tracker = dashboard.ApproachTracker({"approach_cm": 80, "approach_hold_s": 1, "approach_reset_s": 10}, journal)
    with patch.object(dashboard.threading, "Thread"):
        session = dashboard.StopwatchSession(
            Mock(), Mock(), journal, tracker, 600, presence_timeout_s=30,
            presence_range_cm=80, presence_sample_max_age_s=3,
        )
    session._check_frame = Mock(return_value={"state": "incomplete", "candidates": 4})
    session._validate_start(datetime(2026, 11, 13, 12), 100, b"frame", None, None)

    def sample(at, first=120, second=None, second_result="out_of_range"):
        clock.return_value = at
        session.on_presence_sample(
            {"Sensor 1": first, "Sensor 2": second},
            {"Sensor 1": "valid", "Sensor 2": second_result},
        )

    return session, clock, sample, tmp_path


def rows(path):
    with path.open(newline="") as source:
        return list(csv.DictReader(source))


def test_continuous_absence_saves_once_and_excludes_buffer(rig):
    session, clock, sample, data = rig
    for at in range(220, 250):
        sample(at)
        session._check_timeouts()
        assert session.status()["state"] == "running"
    sample(250)
    session._check_timeouts()
    session._check_timeouts()
    assert session.status()["state"] == "ready"
    saved = rows(data / "sessions.csv")
    assert len(saved) == 1
    assert saved[0]["completed"] == "abandoned"
    assert saved[0]["solve_time_s"] == "120.0"  # closes at 2:30; records 2:00
    assert saved[0]["stop_ts"] == "2026-11-13T12:02:00"
    assert "absence_buffer_excluded_s=30" in saved[0]["notes"]
    attempt = rows(data / "attempts.csv")[0]
    assert attempt["end_reason"] == "absence"
    assert attempt["attempt_time_s"] == "120.0"
    assert attempt["attempt_end_ts"] == saved[0]["stop_ts"]


@pytest.mark.parametrize("sensor", [1, 2])
def test_either_sensor_keeps_session_alive_and_return_resets_buffer(rig, sensor):
    session, clock, sample, data = rig
    for at in range(110, 139):
        sample(at)
    for at in (139, 140):
        sample(at, first=60 if sensor == 1 else 120,
               second=60 if sensor == 2 else None,
               second_result="valid" if sensor == 2 else "out_of_range")
    assert session.status()["presence"]["state"] == "present"
    for at in range(141, 171):
        sample(at)
        session._check_timeouts()
    assert session.status()["state"] == "running"
    assert not rows(data / "sessions.csv")
    sample(171)
    session._check_timeouts()
    assert session.status()["state"] == "ready"


def test_stray_near_echo_does_not_restart_absence_buffer(rig):
    session, clock, sample, data = rig
    for at in range(110, 141):
        sample(at, first=30 if at == 125 else 120)
        session._check_timeouts()
    assert session.status()["state"] == "ready"
    assert rows(data / "sessions.csv")[0]["solve_time_s"] == "10.0"


def test_return_at_deadline_is_checked_before_abandoning(rig):
    session, clock, sample, data = rig
    for at in range(110, 140):
        sample(at)
    for at in (139.5, 140, 140.5):
        sample(at, first=60)
        session._check_timeouts()
    assert session.status()["state"] == "running"
    assert session.status()["presence"]["state"] == "present"


@pytest.mark.parametrize("fault", ["no_rising_edge", "no_falling_edge", "echo_high_before_trigger", "reader_error: OSError"])
def test_fault_is_uncertain_and_cannot_close_session(rig, fault):
    session, clock, sample, data = rig
    for at in range(110, 139):
        sample(at)
    sample(139, second_result=fault)
    session._check_timeouts()
    assert session.status()["presence"]["state"] == "unknown"
    for at in range(140, 169):
        sample(at)
        session._check_timeouts()
    assert session.status()["state"] == "running"


def test_stale_polling_does_not_count_as_absence(rig):
    session, clock, sample, data = rig
    sample(110)
    clock.return_value = 145
    session._check_timeouts()
    assert session.status()["state"] == "running"
    assert session.status()["presence"]["state"] == "unknown"
    sample(146)
    assert session.status()["presence"]["remaining_s"] == 30


def test_stop_verification_cannot_write_completion_after_absence_deadline(rig):
    session, clock, sample, data = rig
    for at in range(110, 141):
        sample(at)
    session._state = "verifying_stop"
    session._check_frame.return_value = {"state": "complete", "shape_score": 0, "area_ratio": 1}
    session._verify_stop(40, b"frame", session._session_id)
    session._check_timeouts()
    assert [row["completed"] for row in rows(data / "sessions.csv")] == ["abandoned"]


def test_ten_minute_fallback_keeps_full_duration(rig):
    session, clock, sample, data = rig
    sample(700, first=60)
    session._check_timeouts()
    saved = rows(data / "sessions.csv")[0]
    assert saved["solve_time_s"] == "600.0"
    assert "safety timeout after 600 s" in saved["notes"]
    assert rows(data / "attempts.csv")[0]["end_reason"] == "timeout"


def test_next_session_gets_a_new_absence_buffer(rig):
    session, clock, sample, data = rig
    for at in range(110, 141):
        sample(at)
    session._check_timeouts()
    session._validate_start(datetime(2026, 11, 13, 12, 1), 160, b"frame", None, None)
    sample(161)
    session._check_timeouts()
    assert session.status()["state"] == "running"
    assert session.status()["presence"]["remaining_s"] == 30
