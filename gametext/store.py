"""Per-session SQLite store for extraction: what was sent, what came back, nothing overwritten.

One file per session (`<session>/extract.sqlite`). A frame moves pending -> submitted -> done
(or failed, with the error kept; or missing, if its image file is gone). Results are written once;
re-running only picks up frames that are not done, so an interrupted run resumes where it stopped
and never pays twice.

`attempts` counts only failures that are the frame's own fault (a bad request, unparsable output).
Account, network and rate-limit errors are recorded but don't use up a frame's retries.

`Store(session, readonly=True)` opens the database without changing it (no migration, no frame
registration): use it for analysis of real sessions.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS frames (
    file        TEXT PRIMARY KEY,
    t           REAL,
    captured_at TEXT,
    status      TEXT NOT NULL DEFAULT 'pending',   -- pending | submitted | done | failed | missing
    batch_id    TEXT,
    attempts    INTEGER NOT NULL DEFAULT 0,
    error       TEXT
);
CREATE TABLE IF NOT EXISTS results (
    file          TEXT PRIMARY KEY REFERENCES frames(file),
    screen        TEXT NOT NULL,
    raw_json      TEXT NOT NULL,
    model         TEXT,
    via           TEXT,                            -- batch | direct
    input_tokens  INTEGER,
    output_tokens INTEGER,
    extracted_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lines (
    file     TEXT NOT NULL REFERENCES results(file),
    idx      INTEGER NOT NULL,
    speaker  TEXT NOT NULL,
    japanese TEXT NOT NULL,
    reading  TEXT NOT NULL,
    english  TEXT NOT NULL,
    complete INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (file, idx)
);
CREATE TABLE IF NOT EXISTS batches (
    id         TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    n_requests INTEGER NOT NULL,
    status     TEXT NOT NULL                       -- in_progress | collected
);
"""


class Store:
    def __init__(self, session_dir: Path, readonly: bool = False):
        self.session_dir = Path(session_dir)
        self.readonly = readonly
        self.bad_index_lines = 0       # unreadable lines in captures.jsonl (e.g. cut off by a hard stop)
        path = self.session_dir / "extract.sqlite"
        if readonly:
            if not path.exists():
                raise FileNotFoundError(f"No extract.sqlite in {self.session_dir}")
            self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            self.db.row_factory = sqlite3.Row
            return
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(lines)")}
        if "complete" not in cols:      # databases created before the flag existed
            self.db.execute("ALTER TABLE lines ADD COLUMN complete INTEGER NOT NULL DEFAULT 1")
        self._register_frames()

    def _register_frames(self) -> None:
        """Add any captured frame not yet known (from captures.jsonl). Existing rows are untouched.
        Unreadable lines are skipped and counted in `bad_index_lines`."""
        index = self.session_dir / "captures.jsonl"
        if not index.exists():
            return
        with self.db:
            for line in index.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    file = rec["file"]
                except (json.JSONDecodeError, KeyError, TypeError):
                    self.bad_index_lines += 1
                    continue
                self.db.execute("INSERT OR IGNORE INTO frames (file, t, captured_at) VALUES (?, ?, ?)",
                                (file, rec.get("t"), rec.get("captured_at")))
            # A frame marked missing whose file is back goes back in the queue.
            for r in self.db.execute("SELECT file FROM frames WHERE status = 'missing'").fetchall():
                if (self.session_dir / "frames" / r["file"]).exists():
                    self.db.execute("UPDATE frames SET status = 'pending', error = NULL WHERE file = ?",
                                    (r["file"],))

    # --- queries -----------------------------------------------------------------------------
    def todo(self, max_attempts: int = 3, limit: int | None = None) -> list[str]:
        """Frames to send next. Called only when about to send, so a status check in another
        terminal never touches a frame that a running --direct is sending."""
        if limit is not None and limit < 1:
            raise ValueError("limit must be at least 1")
        with self.db:
            # A --direct run stopped mid-request (Ctrl+C, crash) leaves its frame 'submitted' with no
            # batch; nothing is waiting for it, so put it back in the queue.
            self.db.execute("UPDATE frames SET status = 'pending' WHERE status = 'submitted' AND batch_id IS NULL")
        sql = ("SELECT file FROM frames WHERE status IN ('pending', 'failed') AND attempts < ? "
               "ORDER BY t, file")
        rows = self.db.execute(sql + (f" LIMIT {int(limit)}" if limit else ""), (max_attempts,))
        return [r["file"] for r in rows]

    def gave_up(self, max_attempts: int = 3) -> list[tuple[str, str]]:
        """Frames that used up their retries: (file, last error)."""
        return [(r["file"], r["error"] or "") for r in self.db.execute(
            "SELECT file, error FROM frames WHERE status = 'failed' AND attempts >= ? ORDER BY t, file",
            (max_attempts,))]

    def errors(self) -> list[tuple[str, str, int, str]]:
        """Every frame not done that has an error or is missing: (file, status, attempts, error)."""
        return [(r["file"], r["status"], r["attempts"], r["error"] or "") for r in self.db.execute(
            "SELECT file, status, attempts, error FROM frames WHERE status IN ('failed', 'missing') "
            "ORDER BY t, file")]

    def open_batches(self) -> list[str]:
        return [r["id"] for r in self.db.execute("SELECT id FROM batches WHERE status = 'in_progress'")]

    def files_in_batch(self, batch_id: str) -> list[str]:
        return [r["file"] for r in self.db.execute("SELECT file FROM frames WHERE batch_id = ?", (batch_id,))]

    def counts(self) -> dict[str, int]:
        return {r["status"]: r["n"] for r in
                self.db.execute("SELECT status, COUNT(*) AS n FROM frames GROUP BY status")}

    def usage(self) -> dict[str, int]:
        r = self.db.execute("SELECT via, SUM(input_tokens) AS i, SUM(output_tokens) AS o, COUNT(*) AS n "
                            "FROM results GROUP BY via").fetchall()
        return {row["via"]: (row["n"], row["i"] or 0, row["o"] or 0) for row in r}

    def ordered_results(self):
        """(file, t, screen, [line rows]) in capture order, for dedup/export."""
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(lines)")}
        complete = "complete" if "complete" in cols else "1 AS complete"   # read-only, pre-flag database
        for r in self.db.execute("SELECT f.file, f.t, r.screen FROM frames f JOIN results r USING (file) "
                                 "ORDER BY f.t, f.file").fetchall():
            lines = self.db.execute(f"SELECT speaker, japanese, reading, english, {complete} FROM lines "
                                    "WHERE file = ? ORDER BY idx", (r["file"],)).fetchall()
            yield r["file"], r["t"], r["screen"], [dict(x) for x in lines]

    # --- updates -----------------------------------------------------------------------------
    def mark_submitted(self, files: list[str], batch_id: str | None) -> None:
        with self.db:
            if batch_id:
                self.db.execute("INSERT INTO batches (id, created_at, n_requests, status) VALUES (?, ?, ?, ?)",
                                (batch_id, _now(), len(files), "in_progress"))
            self.db.executemany("UPDATE frames SET status = 'submitted', batch_id = ? WHERE file = ?",
                                [(batch_id, f) for f in files])

    def release(self, file: str) -> None:
        """Put a frame that was being sent back in the queue, unchanged (e.g. the run was stopped)."""
        with self.db:
            self.db.execute("UPDATE frames SET status = 'pending', batch_id = NULL "
                            "WHERE file = ? AND status = 'submitted'", (file,))

    def mark_missing(self, file: str) -> None:
        with self.db:
            self.db.execute("UPDATE frames SET status = 'missing', error = 'frame file not found' "
                            "WHERE file = ? AND status != 'done'", (file,))

    def save_result(self, file: str, data: dict, model: str, via: str, usage) -> bool:
        """Store one extraction. Returns False (and changes nothing) if this frame already has a result."""
        if self.db.execute("SELECT 1 FROM results WHERE file = ?", (file,)).fetchone():
            return False
        with self.db:
            self.db.execute("INSERT INTO results VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                            (file, data["screen"], json.dumps(data, ensure_ascii=False), model, via,
                             getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None), _now()))
            self.db.executemany("INSERT INTO lines VALUES (?, ?, ?, ?, ?, ?, ?)",
                                [(file, i, ln["speaker"], ln["japanese"], ln["reading"], ln["english"],
                                  int(ln.get("complete", True)))
                                 for i, ln in enumerate(data["lines"])])
            self.db.execute("UPDATE frames SET status = 'done', error = NULL WHERE file = ?", (file,))
        return True

    def save_failure(self, file: str, error: str, count_attempt: bool = True) -> None:
        """Record a failed extraction. `count_attempt=False` for errors that aren't the frame's fault
        (account, network, rate limit): the error is kept but the frame's retries are not used up."""
        with self.db:
            self.db.execute("UPDATE frames SET status = 'failed', error = ?, attempts = attempts + ? "
                            "WHERE file = ? AND status != 'done'", (error[:500], int(count_attempt), file))

    def drop_batch(self, batch_id: str) -> int:
        """A batch the API no longer knows (results expire after 29 days): its frames go back in the
        queue without using up attempts. Returns how many."""
        with self.db:
            self.db.execute("UPDATE batches SET status = 'expired' WHERE id = ?", (batch_id,))
            return self.db.execute("UPDATE frames SET status = 'pending', batch_id = NULL "
                                   "WHERE batch_id = ? AND status = 'submitted'", (batch_id,)).rowcount

    def close_batch(self, batch_id: str) -> None:
        with self.db:
            self.db.execute("UPDATE batches SET status = 'collected' WHERE id = ?", (batch_id,))
            # Anything from this batch without a result (lost/expired) goes back in the queue.
            self.db.execute("UPDATE frames SET status = 'failed', error = 'no result in batch' "
                            "WHERE batch_id = ? AND status = 'submitted'", (batch_id,))


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
