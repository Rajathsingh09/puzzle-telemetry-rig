import csv
import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from datalog.funnel import summarize


def write_csv(path, rows):
    with path.open("w", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def test_linked_cohort_excludes_history_and_unresolved(tmp_path):
    write_csv(tmp_path / "approaches.csv", [
        {"approach_id": "1", "approach_ts": "2026-11-01T10:00:00", "outcome": "pass_by", "session_id": "", "approach_to_engagement_s": ""},
        {"approach_id": "2", "approach_ts": "2026-11-01T10:01:00", "outcome": "engaged", "session_id": "s1", "approach_to_engagement_s": "4"},
        {"approach_id": "3", "approach_ts": "2026-11-01T10:02:00", "outcome": "engaged", "session_id": "s2", "approach_to_engagement_s": "6"},
        {"approach_id": "4", "approach_ts": "2026-11-01T10:03:00", "outcome": "engaged", "session_id": "s3", "approach_to_engagement_s": "8"},
    ])
    write_csv(tmp_path / "sessions.csv", [
        {"session_id": "old", "completed": "yes", "solve_time_s": "20", "notes": ""},
        {"session_id": "s1", "completed": "yes", "solve_time_s": "70", "notes": ""},
        {"session_id": "s2", "completed": "abandoned", "solve_time_s": "600", "notes": "abandoned: safety timeout after 600 s"},
    ])
    write_csv(tmp_path / "attempts.csv", [
        {"session_id": "s1", "end_reason": "handoff"},
        {"session_id": "s1", "end_reason": "completed"},
        {"session_id": "old", "end_reason": "completed"},
    ])
    result = summarize(tmp_path)
    assert (result["approaches"], result["pass_bys"], result["accepted_starts"]) == (4, 1, 3)
    assert (result["completed"], result["abandoned"], result["unresolved_starts"]) == (1, 1, 1)
    assert result["abandoned_at_current_timeout"] == 1
    assert result["unlinked_historical_sessions"] == 1
    assert result["engagement_pct"] == 75.0
    assert result["completion_given_start_pct"] == 33.3
    assert result["median_approach_to_start_s"] == 6.0
    assert result["median_completed_solve_s"] == 70.0
    assert result["handoffs"] == 1


def test_missing_approach_file_never_turns_old_sessions_into_funnel(tmp_path):
    write_csv(tmp_path / "sessions.csv", [{"session_id": "old", "completed": "yes"}])
    result = summarize(tmp_path)
    assert result["approaches"] == 0
    assert result["completed"] == 0
    assert result["completion_given_start_pct"] is None
    assert result["unlinked_historical_sessions"] == 1


def test_camera_starts_are_visible_without_inventing_sensor_approaches(tmp_path):
    write_csv(tmp_path / 'approaches.csv', [
        {'approach_id': 'a1', 'approach_ts': '2026-11-15T12:00:00', 'outcome': 'engaged',
         'session_id': 'c1', 'engagement_source': 'camera'},
        {'approach_id': 'a2', 'approach_ts': '2026-11-15T12:10:00', 'outcome': 'engaged',
         'session_id': 'b1', 'engagement_source': 'button'},
    ])
    write_csv(tmp_path / 'sessions.csv', [
        {'session_id': 'c1', 'completed': 'yes', 'start_source': 'camera'},
        {'session_id': 'c2', 'completed': 'abandoned', 'start_source': 'camera'},
        {'session_id': 'b1', 'completed': 'yes', 'start_source': 'button'},
        {'session_id': 'old', 'completed': 'yes', 'start_source': ''},
    ])
    result = summarize(tmp_path)
    assert result['approaches'] == 2
    assert result['accepted_starts'] == 2
    assert result['completed'] == 2
    assert result['camera_starts'] == 1
    assert result['button_starts'] == 1
    assert result['unlinked_camera_sessions'] == 1
    assert result['unlinked_camera_abandoned'] == 1
    assert result['unlinked_historical_sessions'] == 1
