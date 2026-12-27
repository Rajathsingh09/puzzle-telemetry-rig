
import csv
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from datalog.funnel import summarize
from datalog.journal import SessionJournal
from datalog.logger import ApproachEventLogger, AttemptLogger, SessionLogger


START = {"start_ts": "2026-11-25T12:00:00", "start_source": "button"}


def test_migration_keeps_originals_and_reserves_ids_above_orphaned_rows(tmp_path):
    legacy_session = {
        **START, "session_id": "2026-11-25_0001", "stop_ts": "2026-11-25T12:00:10",
        "solve_time_s": "10", "completed": "yes",
    }
    SessionLogger(tmp_path).append(legacy_session)
    attempts = AttemptLogger(tmp_path)
    attempts.append({"session_id": "2026-11-25_0095", "attempt_number": 1, "end_reason": "handoff"})
    ApproachEventLogger(tmp_path).append({
        "session_id": "2026-11-25_0096", "approach_id": "a1", "outcome": "engaged",
        "approach_ts": "2026-11-25T12:00:00",
    })
    names = ("sessions.csv", "attempts.csv", "approaches.csv")
    before = {name: (tmp_path / name).read_bytes() for name in names}
    journal = SessionJournal(tmp_path)
    assert journal.begin(START) == "2026-11-25_0097"
    reopened = SessionJournal(tmp_path)
    reopened.recover_interrupted()
    reopened.recover_interrupted()
    assert reopened.begin(START) == "2026-11-25_0098"
    records = journal.snapshot(journal.path)
    assert [row["completed"] for row in records["sessions"]] == ["yes", "interrupted"]
    for name in names:
        assert (tmp_path / "before-journal" / name).read_bytes() == before[name]


def test_csv_error_after_commit_keeps_data_and_can_republish(tmp_path):
    journal = SessionJournal(tmp_path)
    session_id = journal.begin(START)
    outcome = {"session_id": session_id, "completed": "yes", "solve_time_s": "10",
               "stop_ts": "2026-11-25T12:00:10"}
    attempt = {"session_id": session_id, "attempt_number": 1, "end_reason": "completed"}
    with patch("datalog.journal.os.replace", side_effect=PermissionError("CSV is open")):
        journal.finish(outcome, attempt)
        assert journal.export_error == "CSV is open"
        with (tmp_path / "sessions.csv").open(newline="") as source:
            assert not list(csv.DictReader(source))
    records = journal.snapshot(journal.path)
    assert len(records["sessions"]) == len(records["attempts"]) == 1
    assert records["open"] == []
    journal.retry_exports()
    assert journal.export_error is None
    for filename in ("sessions.csv", "attempts.csv"):
        with (tmp_path / filename).open(newline="") as source:
            assert [row["session_id"] for row in csv.DictReader(source)] == [session_id]


def test_concurrent_starts_reserve_unique_ids(tmp_path):
    journal = SessionJournal(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(journal.begin, [START] * 12))
    assert len(set(ids)) == 12
    assert len(journal.snapshot(journal.path)["open"]) == 12


def test_ambiguous_legacy_approaches_do_not_double_count_one_outcome(tmp_path):
    session_id = "2026-11-25_0001"
    for number in (1, 2):
        ApproachEventLogger(tmp_path).append({
            "session_id": session_id, "approach_id": str(number), "outcome": "engaged",
            "approach_ts": f"2026-11-25T12:00:0{number}",
        })
    SessionLogger(tmp_path).append({
        **START, "session_id": session_id, "stop_ts": "2026-11-25T12:00:10",
        "solve_time_s": "10", "completed": "yes",
    })
    SessionJournal(tmp_path)
    funnel = summarize(tmp_path)
    assert funnel["ambiguous_linked_ids"] == 1
    assert (funnel["completed"], funnel["unresolved_starts"]) == (0, 2)
