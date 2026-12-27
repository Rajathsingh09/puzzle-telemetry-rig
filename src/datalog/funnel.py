"""Read-only funnel of linked approaches, sessions and attempts from SQLite or CSV."""

import csv
import json
import math
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path

if __package__ in {None, ""}:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datalog.journal import DATABASE_NAME, SessionJournal


def _rows(path):
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as source:
        return list(csv.DictReader(source))


def _median(rows, key):
    values = []
    for row in rows:
        try:
            values.append(float(row[key]))
        except (KeyError, TypeError, ValueError):
            pass
    return round(statistics.median(values), 1) if values else None


def _rate(numerator, denominator):
    return round(100 * numerator / denominator, 1) if denominator else None


def _valid_outcome(row):
    if row.get("completed") not in {"yes", "abandoned"}:
        return True
    try:
        if "solve_time_s" in row:
            duration = float(row["solve_time_s"])
            if not math.isfinite(duration) or duration < 0:
                return False
        if "start_ts" in row or "stop_ts" in row:
            if datetime.fromisoformat(row["stop_ts"]) < datetime.fromisoformat(row["start_ts"]):
                return False
    except (KeyError, TypeError, ValueError):
        return False
    return True


def summarize(data_dir, timeout_s=600):
    """Count only a matched approach cohort; never mix pre-logger sessions into rates."""
    data_dir = Path(data_dir)
    database = data_dir / DATABASE_NAME
    if database.exists():
        recorded = SessionJournal.snapshot(database)
        approaches, sessions, attempts = (recorded[kind] for kind in ("approaches", "sessions", "attempts"))
        active_ids = {row["session_id"] for row in recorded["open"]}
    else:
        approaches = _rows(data_dir / "approaches.csv")
        sessions = _rows(data_dir / "sessions.csv")
        attempts = _rows(data_dir / "attempts.csv")
        active_ids = set()
    # A duplicate session ID makes its outcome ambiguous. Exclude it from the
    # matched outcome until the source data is repaired.
    by_session = {}
    session_counts = Counter(row.get("session_id", "") for row in sessions)
    for row in sessions:
        sid = row.get("session_id", "")
        if sid and session_counts[sid] == 1 and _valid_outcome(row):
            by_session[sid] = row

    seen = set()
    cohort = []
    for row in approaches:
        key = (row.get("approach_id", ""), row.get("approach_ts", ""))
        if key in seen:
            continue
        seen.add(key)
        cohort.append(row)

    engaged = [r for r in cohort if r.get("outcome") == "engaged"]
    pass_bys = [r for r in cohort if r.get("outcome") == "pass_by"]
    other_approaches = len(cohort) - len(engaged) - len(pass_bys)
    approach_links = Counter(row.get("session_id") for row in engaged)
    matched = [(r, by_session[r["session_id"]]) for r in engaged
               if r.get("session_id") in by_session and approach_links[r["session_id"]] == 1]
    complete = [(a, s) for a, s in matched if s.get("completed") == "yes"]
    abandoned = [(a, s) for a, s in matched if s.get("completed") == "abandoned"]
    unresolved = len(engaged) - len(complete) - len(abandoned)
    ten_minute_abandoned = sum(
        f"safety timeout after {int(timeout_s)} s" in (s.get("notes") or "")
        or (s.get("stop_source") == "timeout"
            and f"beyond {timeout_s:g} s benchmark" in (s.get("notes") or ""))
        for _, s in abandoned
    )
    linked_ids = {a.get("session_id") for a in engaged if a.get("session_id")}
    linked_attempts = [r for r in attempts if r.get("session_id") in linked_ids]
    camera_starts = sum((a.get("engagement_source") or by_session.get(a.get("session_id"), {}).get("start_source")) == "camera"
                        for a in engaged)
    unlinked_camera = [s for sid, s in by_session.items() if sid not in linked_ids and s.get("start_source") == "camera"]
    valid_approach_times = [a.get("approach_ts") for a in cohort if a.get("approach_ts")]
    return {
        "scope": "recorded approach episodes only",
        "first_approach": min(valid_approach_times) if valid_approach_times else None,
        "last_approach": max(valid_approach_times) if valid_approach_times else None,
        "timeout_s": timeout_s,
        "approaches": len(cohort),
        "pass_bys": len(pass_bys),
        "accepted_starts": len(engaged),
        "completed": len(complete),
        "abandoned": len(abandoned),
        "abandoned_at_current_timeout": ten_minute_abandoned,
        "abandoned_other_or_unknown_timeout": len(abandoned) - ten_minute_abandoned,
        "unresolved_starts": unresolved,
        "active_starts": sum(a.get("session_id") in active_ids for a in engaged),
        "interrupted_starts": sum(s.get("completed") == "interrupted" for _, s in matched),
        "ambiguous_linked_ids": sum(bool(sid) and count > 1 for sid, count in approach_links.items()),
        "invalid_outcome_rows": sum(not _valid_outcome(s) for s in sessions),
        "other_approach_outcomes": other_approaches,
        "unlinked_historical_sessions": sum(s.get("session_id") not in linked_ids
                                             and s.get("start_source") not in {"camera", "button"} for s in sessions),
        "camera_starts": camera_starts,
        "unlinked_button_sessions": sum(row.get("start_source") == "button" and sid not in linked_ids
                                        for sid, row in by_session.items()),
        "button_starts": len(engaged) - camera_starts,
        "unlinked_camera_sessions": len(unlinked_camera),
        "unlinked_camera_completed": sum(s.get("completed") == "yes" for s in unlinked_camera),
        "unlinked_camera_abandoned": sum(s.get("completed") == "abandoned" for s in unlinked_camera),
        "engagement_pct": _rate(len(engaged), len(cohort)),
        "pass_by_pct": _rate(len(pass_bys), len(cohort)),
        "completion_given_start_pct": _rate(len(complete), len(engaged)),
        "abandonment_given_start_pct": _rate(len(abandoned), len(engaged)),
        "overall_completion_pct": _rate(len(complete), len(cohort)),
        "median_approach_to_start_s": _median(engaged, "approach_to_engagement_s"),
        "median_completed_solve_s": _median([s for _, s in complete], "solve_time_s"),
        "handoffs": sum(r.get("end_reason") == "handoff" for r in linked_attempts),
        "linked_attempts": len(linked_attempts),
        "source_rows": {"approaches": len(approaches), "sessions": len(sessions), "attempts": len(attempts)},
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Summarize the linked Puzzle Rig visitor funnel.")
    parser.add_argument("data_dir", nargs="?", default="data")
    parser.add_argument("--timeout-s", type=int, default=600)
    args = parser.parse_args()
    print(json.dumps(summarize(args.data_dir, args.timeout_s), indent=2))
