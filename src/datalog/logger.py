"""Session logging — one CSV row per puzzle session.

Schema must stay in sync with CLAUDE.md §5. Add a column there first,
then here, never the other way round.
"""

import csv
import os
from datetime import datetime

COLUMNS = [
    "session_id",
    "approach_ts",
    "start_ts",
    "stop_ts",
    "approach_to_start_s",
    "solve_time_s",
    "min_distance_cm",
    "start_sensor1_cm",
    "start_sensor2_cm",
    "start_nearest_cm",
    "pre_start_mean_cm",
    "pre_start_median_cm",
    "pre_start_samples",
    "hand_frames_pct",
    "frames_total",
    "verify_photo",
    "completed",   # yes after verification; abandoned after maximum time or confirmed absence
    # Source and activity evidence distinguish camera/button starts and sessions
    # that continue beyond the ten-minute benchmark; older rows can be blank.
    "start_source",
    "stop_source",
    "baseline_exceeded",
    "post_baseline_s",
    "camera_motion_frames",
    "post_baseline_motion_frames",
    "sensor_near_samples",
    "notes",
]

ATTEMPT_COLUMNS = [
    "session_id",
    "attempt_number",
    "attempt_start_ts",
    "attempt_end_ts",
    "attempt_time_s",
    "end_reason",
    "start_sensor1_cm",
    "start_sensor2_cm",
    "start_nearest_cm",
    "pre_start_mean_cm",
    "pre_start_median_cm",
    "pre_start_samples",
    "notes",
]

CALIBRATION_COLUMNS = [
    "captured_ts",
    "position",
    "sensor1_mean_cm",
    "sensor1_median_cm",
    "sensor1_samples",
    "sensor2_mean_cm",
    "sensor2_median_cm",
    "sensor2_samples",
    "nearest_mean_cm",
    "nearest_median_cm",
    "nearest_samples",
]

APPROACH_COLUMNS = [
    "approach_id",
    "approach_ts",
    "detection_confirmed_ts",
    "detection_delay_s",
    "first_distance_cm",
    "confirmed_distance_cm",
    "end_ts",
    "outcome",
    "session_id",
    "engagement_ts",
    "approach_to_engagement_s",
    "presence_s",
    "sensors",
    "min_distance_cm",
    "start_sensor1_cm",
    "start_sensor2_cm",
    "start_nearest_cm",
    "engagement_source",
    "pre_start_mean_cm",
    "pre_start_median_cm",
    "pre_start_samples",
    "notes",
]


def _ensure_schema(csv_path: str, columns: list[str]) -> None:
    if not os.path.exists(csv_path):
        with open(csv_path, "w", newline="") as destination:
            csv.writer(destination).writerow(columns)
        return
    with open(csv_path, newline="") as source:
        reader = csv.DictReader(source)
        existing = reader.fieldnames or []
        if existing == columns:
            return
        unknown = set(existing) - set(columns)
        if unknown:
            raise ValueError(f"{csv_path} has unknown columns: {sorted(unknown)}")
        rows = list(reader)
    temporary = f"{csv_path}.schema-update"
    with open(temporary, "w", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})
    os.replace(temporary, csv_path)


def _append_row(csv_path: str, columns: list[str], row: dict) -> str:
    unknown = set(row) - set(columns)
    if unknown:
        raise ValueError(f"unknown columns for {csv_path}: {unknown}")
    full = {**{column: "" for column in columns}, **row}
    with open(csv_path, "a", newline="") as destination:
        csv.writer(destination).writerow([full[column] for column in columns])
    return str(full.get("session_id", ""))


class SessionLogger:
    def __init__(self, data_dir="data", csv_name="sessions.csv", images_dir="images"):
        self.data_dir = data_dir
        self.csv_path = os.path.join(data_dir, csv_name)
        self.images_dir = os.path.join(data_dir, images_dir)
        os.makedirs(self.images_dir, exist_ok=True)
        _ensure_schema(self.csv_path, COLUMNS)

    def next_session_id(self) -> str:
        """Sequential id like 2026-08-17_0042 (counter is global, not per-day)."""
        with open(self.csv_path) as f:
            n = sum(1 for _ in f) - 1  # minus header row
        return f"{datetime.now():%Y-%m-%d}_{n + 1:04d}"

    def append(self, row: dict) -> str:
        """Write one session row; missing columns are stored empty."""
        return _append_row(self.csv_path, COLUMNS, row)


class AttemptLogger:
    """One row per player attempt within a group puzzle session."""

    def __init__(self, data_dir="data", csv_name="attempts.csv"):
        os.makedirs(data_dir, exist_ok=True)
        self.csv_path = os.path.join(data_dir, csv_name)
        _ensure_schema(self.csv_path, ATTEMPT_COLUMNS)

    def append(self, row: dict) -> str:
        return _append_row(self.csv_path, ATTEMPT_COLUMNS, row)


class SensorCalibrationLogger:
    """Named left/centre/right captures used to validate the physical sensor aim."""

    def __init__(self, data_dir="data", csv_name="sensor_calibration.csv"):
        os.makedirs(data_dir, exist_ok=True)
        self.csv_path = os.path.join(data_dir, csv_name)
        _ensure_schema(self.csv_path, CALIBRATION_COLUMNS)

    def append(self, row: dict) -> str:
        _append_row(self.csv_path, CALIBRATION_COLUMNS, row)
        return row.get("position", "")


class ApproachEventLogger:
    """One row for every sustained approach, including non-engaged pass-bys."""

    def __init__(self, data_dir="data", csv_name="approaches.csv"):
        os.makedirs(data_dir, exist_ok=True)
        self.csv_path = os.path.join(data_dir, csv_name)
        _ensure_schema(self.csv_path, APPROACH_COLUMNS)

    def append(self, row: dict) -> str:
        _append_row(self.csv_path, APPROACH_COLUMNS, row)
        return str(row.get("approach_id", ""))
