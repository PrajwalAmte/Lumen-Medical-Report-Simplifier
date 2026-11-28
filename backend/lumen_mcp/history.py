"""
Private, local history of lab results — what makes trends possible.

Stored: for each saved report its date, an optional label you chose, how it
was read (PDF text / OCR), and each test's value, unit, printed range and
high/low status.  Never stored: names, IDs, file paths or report text.

The database lives in ``$LUMEN_HOME`` (default ``~/.lumen``), in a directory
only you can open (0700) with a file only you can read (0600).  Nothing here
touches the network.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Sequence

SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    content_hash TEXT NOT NULL UNIQUE,
    report_date  TEXT NOT NULL,
    label        TEXT,
    read_from    TEXT NOT NULL,
    saved_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS results (
    report_id  INTEGER NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    test_id    TEXT NOT NULL,
    value      REAL NOT NULL,
    unit       TEXT NOT NULL DEFAULT '',
    qualifier  TEXT NOT NULL DEFAULT '',
    ref_min    REAL,
    ref_max    REAL,
    ref_source TEXT NOT NULL DEFAULT '',
    direction  TEXT,
    PRIMARY KEY (report_id, test_id)
);
CREATE INDEX IF NOT EXISTS ix_results_test ON results(test_id);
"""


def default_home() -> Path:
    return Path(os.environ.get("LUMEN_HOME") or Path.home() / ".lumen")


@dataclass(frozen=True)
class StoredResult:
    test_id: str
    value: float
    unit: str = ""
    qualifier: str = ""          # "" | "<" | ">"
    ref_min: Optional[float] = None
    ref_max: Optional[float] = None
    ref_source: str = ""         # "report" | "catalog"
    direction: Optional[str] = None   # "high" | "low" | None (within range)


@dataclass(frozen=True)
class SavedReport:
    id: int
    report_date: date
    label: Optional[str]
    read_from: str
    saved_at: str
    tests: int


@dataclass(frozen=True)
class Point:
    """One test result at one report date."""
    report_id: int
    report_date: date
    value: float
    unit: str
    qualifier: str
    ref_min: Optional[float]
    ref_max: Optional[float]
    direction: Optional[str]


@dataclass(frozen=True)
class SaveOutcome:
    report: SavedReport
    created: bool     # False: this exact report was already saved


class HistoryStore:
    def __init__(self, directory: Optional[Path] = None):
        self.directory = Path(directory) if directory else default_home()
        self.path = self.directory / "history.db"

    # ---- writing ---------------------------------------------------------

    def save(
        self,
        results: Sequence[StoredResult],
        report_date: date,
        read_from: str,
        label: Optional[str] = None,
    ) -> SaveOutcome:
        """Save one report.  Saving the same values for the same date again is a no-op."""
        digest = _fingerprint(report_date, results)
        with self._db(create=True) as db:
            row = db.execute("SELECT id FROM reports WHERE content_hash = ?", (digest,)).fetchone()
            if row:
                return SaveOutcome(self._report(db, row[0]), created=False)
            cur = db.execute(
                "INSERT INTO reports (content_hash, report_date, label, read_from, saved_at) VALUES (?,?,?,?,?)",
                (digest, report_date.isoformat(), label, read_from, datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            report_id = cur.lastrowid
            db.executemany(
                "INSERT INTO results (report_id, test_id, value, unit, qualifier, ref_min, ref_max, ref_source, direction)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                [(report_id, r.test_id, r.value, r.unit, r.qualifier, r.ref_min, r.ref_max, r.ref_source, r.direction)
                 for r in results],
            )
            return SaveOutcome(self._report(db, report_id), created=True)

    def delete(self, report_id: int) -> bool:
        with self._db(create=False) as db:
            if db is None:
                return False
            return db.execute("DELETE FROM reports WHERE id = ?", (report_id,)).rowcount > 0

    def delete_all(self) -> int:
        with self._db(create=False) as db:
            if db is None:
                return 0
            count = db.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
            db.execute("DELETE FROM reports")
            return count

    # ---- reading ---------------------------------------------------------

    def reports(self) -> List[SavedReport]:
        """Newest first."""
        with self._db(create=False) as db:
            if db is None:
                return []
            ids = [r[0] for r in db.execute("SELECT id FROM reports ORDER BY report_date DESC, id DESC")]
            return [self._report(db, i) for i in ids]

    def series(self, test_id: str) -> List[Point]:
        """Every saved result for one test, oldest first."""
        return self.all_series(only=test_id).get(test_id, [])

    def all_series(self, only: Optional[str] = None) -> Dict[str, List[Point]]:
        query = (
            "SELECT r.test_id, r.report_id, p.report_date, r.value, r.unit, r.qualifier, r.ref_min, r.ref_max, r.direction"
            " FROM results r JOIN reports p ON p.id = r.report_id"
            + (" WHERE r.test_id = ?" if only else "")
            + " ORDER BY p.report_date, r.report_id"
        )
        out: Dict[str, List[Point]] = {}
        with self._db(create=False) as db:
            if db is None:
                return out
            for row in db.execute(query, (only,) if only else ()):
                out.setdefault(row[0], []).append(Point(
                    report_id=row[1], report_date=date.fromisoformat(row[2]), value=row[3], unit=row[4],
                    qualifier=row[5], ref_min=row[6], ref_max=row[7], direction=row[8],
                ))
        return out

    # ---- internals -------------------------------------------------------

    @staticmethod
    def _report(db: sqlite3.Connection, report_id: int) -> SavedReport:
        row = db.execute(
            "SELECT id, report_date, label, read_from, saved_at,"
            " (SELECT COUNT(*) FROM results WHERE report_id = reports.id) FROM reports WHERE id = ?",
            (report_id,),
        ).fetchone()
        return SavedReport(row[0], date.fromisoformat(row[1]), row[2], row[3], row[4], row[5])

    @contextmanager
    def _db(self, create: bool) -> Iterator[Optional[sqlite3.Connection]]:
        """A connection that commits on success.  Reads never create files."""
        if not self.path.exists():
            if not create:
                yield None
                return
            self._create_private_directory()
        with closing(sqlite3.connect(self.path)) as conn:
            os.chmod(self.path, 0o600)
            conn.execute("PRAGMA foreign_keys = ON")
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            with conn:
                yield conn

    def _create_private_directory(self) -> None:
        if not self.directory.exists():
            self.directory.mkdir(parents=True)
            os.chmod(self.directory, 0o700)


def _fingerprint(report_date: date, results: Sequence[StoredResult]) -> str:
    h = hashlib.sha256(report_date.isoformat().encode())
    for r in sorted(results, key=lambda r: r.test_id):
        h.update(f"|{r.test_id}={round(r.value, 6)!r}{r.unit}{r.qualifier}".encode())
    return h.hexdigest()
