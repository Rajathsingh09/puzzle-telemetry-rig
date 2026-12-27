"""Durable session records, with CSV exports for the existing analysis tools."""

import csv
import json
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
from contextlib import closing, contextmanager
from pathlib import Path

from .logger import APPROACH_COLUMNS, ATTEMPT_COLUMNS, COLUMNS

DATABASE_NAME = "telemetry.sqlite3"
EXPORTS = {"sessions": "sessions.csv", "attempts": "attempts.csv", "approaches": "approaches.csv"}
COLUMNS_BY_KIND = {"sessions": COLUMNS, "attempts": ATTEMPT_COLUMNS, "approaches": APPROACH_COLUMNS}
LOG = logging.getLogger(__name__)


class SessionJournal:
    """Commit an accepted start, or an outcome and its last attempt, together."""

    def __init__(self, data_dir, session_csv="sessions.csv"):
        self.directory = Path(data_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / DATABASE_NAME
        self.exports = {**EXPORTS, "sessions": session_csv}
        self._lock = threading.Lock()
        self._dirty = set(self.exports)
        self.export_error = None
        with self._write() as db:
            db.execute("CREATE TABLE IF NOT EXISTS counter (slot INTEGER PRIMARY KEY, number INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS open_sessions (id TEXT PRIMARY KEY, row TEXT NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS open_approaches (
                id TEXT NOT NULL, seen_at TEXT NOT NULL, row TEXT NOT NULL, PRIMARY KEY (id, seen_at)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS records (
                seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, row TEXT NOT NULL
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS records_kind_seq ON records (kind, seq)")
            if db.execute("SELECT 1 FROM counter WHERE slot = 1").fetchone() is None:
                self._import_existing(db)

    @contextmanager
    def _write(self, *changed):
        with self._lock, closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
            self._dirty.update(changed)
            self._export_locked(db)

    def _import_existing(self, db):
        highest = 0
        backup = self.directory / "before-journal"
        for kind, name in self.exports.items():
            path = self.directory / name
            if not path.exists():
                continue
            backup.mkdir(exist_ok=True)
            saved = backup / name
            if not saved.exists():
                copying = saved.with_suffix(saved.suffix + ".copying")
                shutil.copyfile(path, copying)
                os.replace(copying, saved)
            with path.open(newline="", encoding="utf-8-sig") as source:
                reader = csv.DictReader(source)
                unknown = set(reader.fieldnames or ()) - set(COLUMNS_BY_KIND[kind])
                if unknown:
                    raise ValueError(f"{name} has unknown columns: {sorted(unknown)}")
                for row in reader:
                    self._insert(db, kind, {key: value for key, value in row.items() if key is not None})
                    suffix = (row.get("session_id") or "").rsplit("_", 1)[-1]
                    if suffix.isascii() and suffix.isdecimal():
                        highest = max(highest, int(suffix))
        db.execute("INSERT INTO counter (slot, number) VALUES (1, ?)", (highest,))

    @staticmethod
    def _insert(db, kind, row):
        unknown = set(row) - set(COLUMNS_BY_KIND[kind])
        if unknown:
            raise ValueError(f"unknown {kind} columns: {sorted(unknown)}")
        db.execute("INSERT INTO records (kind, row) VALUES (?, ?)", (kind, json.dumps(row)))

    @staticmethod
    def _rows(db, kind):
        return [json.loads(row) for (row,) in db.execute(
            "SELECT row FROM records WHERE kind = ? ORDER BY seq", (kind,)
        )]

    def _export_locked(self, db):
        try:
            for kind in tuple(self._dirty):
                destination = self.directory / self.exports[kind]
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", newline="", delete=False, dir=self.directory,
                    prefix=f".{destination.name}.", suffix=".tmp",
                ) as output:
                    temporary = Path(output.name)
                    try:
                        writer = csv.DictWriter(output, COLUMNS_BY_KIND[kind])
                        writer.writeheader()
                        writer.writerows(self._rows(db, kind))
                        output.close()
                        os.replace(temporary, destination)
                    finally:
                        if not output.closed:
                            output.close()
                        temporary.unlink(missing_ok=True)
                self._dirty.remove(kind)
        except (OSError, sqlite3.Error) as exc:
            self._report_export_error(exc)
        else:
            self.export_error = None

    def _report_export_error(self, exc):
        if self.export_error != str(exc):
            LOG.error("Telemetry saved in SQLite; CSV export will be retried: %s", exc)
        self.export_error = str(exc)

    def retry_exports(self):
        with self._lock:
            if self._dirty:
                try:
                    with closing(sqlite3.connect(self.path)) as db:
                        self._export_locked(db)
                except sqlite3.Error as exc:
                    self._report_export_error(exc)

    def begin(self, row, approach=None):
        """Persist the start and any approach before the timer is accepted."""
        changed = ("approaches",) if approach is not None else ()
        with self._write(*changed) as db:
            number = db.execute("SELECT number FROM counter WHERE slot = 1").fetchone()[0] + 1
            session_id = f"{row['start_ts'][:10]}_{number:04d}"
            db.execute("UPDATE counter SET number = ? WHERE slot = 1", (number,))
            db.execute("INSERT INTO open_sessions (id, row) VALUES (?, ?)",
                       (session_id, json.dumps({**row, "session_id": session_id})))
            if approach is not None:
                self._close_approach(db, {**approach, "session_id": session_id})
        return session_id

    def remember_approach(self, row):
        """Keep a confirmed detection across power loss before it can be classified."""
        with self._write() as db:
            db.execute("INSERT OR IGNORE INTO open_approaches (id, seen_at, row) VALUES (?, ?, ?)",
                       (row["approach_id"], row["approach_ts"], json.dumps(row)))

    @classmethod
    def _close_approach(cls, db, row):
        cls._insert(db, "approaches", row)
        db.execute("DELETE FROM open_approaches WHERE id = ? AND seen_at = ?",
                   (row["approach_id"], row["approach_ts"]))

    def append(self, row):
        """Record an approach that ended without an accepted start."""
        with self._write("approaches") as db:
            self._close_approach(db, row)

    def append_attempt(self, row):
        with self._write("attempts") as db:
            if db.execute("SELECT 1 FROM open_sessions WHERE id = ?", (row["session_id"],)).fetchone() is None:
                raise ValueError("cannot save an attempt for a closed session")
            self._insert(db, "attempts", row)

    def finish(self, row, attempt):
        """Finish the reserved ID and write its final attempt in one commit."""
        with self._write("sessions", "attempts") as db:
            session_id = row["session_id"]
            pending = db.execute("SELECT row FROM open_sessions WHERE id = ?", (session_id,)).fetchone()
            if pending is None:
                raise ValueError(f"session {session_id} has no open start")
            self._insert(db, "sessions", {**json.loads(pending[0]), **row})
            if attempt is not None:
                if attempt["session_id"] != session_id:
                    raise ValueError("attempt belongs to a different session")
                self._insert(db, "attempts", attempt)
            db.execute("DELETE FROM open_sessions WHERE id = ?", (session_id,))

    def recover_interrupted(self):
        """Called once by the dashboard at process startup."""
        with self._write("sessions", "approaches") as db:
            pending = db.execute("SELECT row FROM open_sessions ORDER BY id").fetchall()
            for (row,) in pending:
                self._insert(db, "sessions", {
                    **json.loads(row), "completed": "interrupted", "stop_source": "restart",
                    "notes": "Accepted start recovered after service restart; outcome is unknown.",
                })
            db.execute("DELETE FROM open_sessions")
            pending = db.execute("SELECT row FROM open_approaches ORDER BY seen_at, id").fetchall()
            for (row,) in pending:
                self._insert(db, "approaches", json.loads(row))
            db.execute("DELETE FROM open_approaches")

    @classmethod
    def snapshot(cls, path):
        """Read all reporting rows from the same committed point in time."""
        with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            records = {kind: cls._rows(db, kind) for kind in EXPORTS}
            records["open"] = [json.loads(row) for (row,) in db.execute("SELECT row FROM open_sessions")]
            return records
