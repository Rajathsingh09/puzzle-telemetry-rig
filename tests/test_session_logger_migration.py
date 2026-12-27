import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from datalog.logger import (
    APPROACH_COLUMNS,
    ATTEMPT_COLUMNS,
    CALIBRATION_COLUMNS,
    COLUMNS,
    ApproachEventLogger,
    AttemptLogger,
    SensorCalibrationLogger,
    SessionLogger,
)


def test_existing_csv_gains_calibration_columns_without_losing_rows(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    csv_path = data / "sessions.csv"
    old_columns = [column for column in COLUMNS if not column.startswith("start_sensor")
                   and not column.startswith("pre_start_")]
    with csv_path.open("w", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=old_columns)
        writer.writeheader()
        writer.writerow({"session_id": "old_0001", "completed": "yes"})

    SessionLogger(str(data))

    with csv_path.open(newline="") as source:
        rows = list(csv.DictReader(source))
        assert source.seekable()
    assert list(rows[0]) == COLUMNS
    assert rows[0]["session_id"] == "old_0001"
    assert rows[0]["pre_start_median_cm"] == ""


def test_attempt_and_calibration_logs_have_stable_headers(tmp_path):
    data = tmp_path / "data"
    AttemptLogger(str(data)).append({"session_id": "group_1", "attempt_number": 1, "end_reason": "handoff"})
    SensorCalibrationLogger(str(data)).append({"captured_ts": "now", "position": "left"})
    ApproachEventLogger(str(data)).append({"approach_id": "a1", "outcome": "pass_by"})

    with (data / "attempts.csv").open(newline="") as source:
        attempts = list(csv.DictReader(source))
    with (data / "sensor_calibration.csv").open(newline="") as source:
        calibration = list(csv.DictReader(source))
    with (data / "approaches.csv").open(newline="") as source:
        approaches = list(csv.DictReader(source))

    assert list(attempts[0]) == ATTEMPT_COLUMNS
    assert attempts[0]["end_reason"] == "handoff"
    assert list(calibration[0]) == CALIBRATION_COLUMNS
    assert calibration[0]["position"] == "left"
    assert list(approaches[0]) == APPROACH_COLUMNS
    assert approaches[0]["outcome"] == "pass_by"
