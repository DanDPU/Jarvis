"""SQLite-backed storage for reminders and monitoring incidents."""
from __future__ import annotations

import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due_at REAL,
    created_at REAL NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    description TEXT NOT NULL,
    diagnosis TEXT,
    proposed_fix TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL,
    resolved_at REAL,
    problem_key TEXT
);

CREATE TABLE IF NOT EXISTS conversation_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    tool_calls TEXT,
    tool_call_id TEXT,
    tool_name TEXT,
    created_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conversation
    ON conversation_messages (conversation_id, id);

CREATE TABLE IF NOT EXISTS log_state (
    path TEXT PRIMARY KEY,
    offset INTEGER NOT NULL,
    inode INTEGER,
    updated_at REAL NOT NULL
);
"""


@dataclass
class Reminder:
    id: int
    text: str
    due_at: Optional[float]
    created_at: float
    done: bool
    notified: bool = False


@dataclass
class Incident:
    id: int
    description: str
    diagnosis: Optional[str]
    proposed_fix: Optional[str]
    status: str
    created_at: float
    resolved_at: Optional[float]
    # Stable identity of the underlying problem (e.g. "disk", "service:nginx"),
    # used to dedupe alerts and to auto-resolve incidents that clear up. The
    # description is for humans and may change between checks (percentages!),
    # so it must never be the dedup key.
    problem_key: Optional[str] = None


class Storage:
    def __init__(self, db_path: str):
        self.db_path = db_path
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            _migrate(conn)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # -- Reminders ---------------------------------------------------
    def add_reminder(self, text: str, due_at: Optional[float] = None) -> Reminder:
        with self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO reminders (text, due_at, created_at, done) VALUES (?, ?, ?, 0)",
                (text, due_at, time.time()),
            )
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
            return _row_to_reminder(row)

    def get_reminder(self, reminder_id: int) -> Reminder:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,)).fetchone()
        return _row_to_reminder(row)

    def list_reminders(self, include_done: bool = False) -> list[Reminder]:
        query = "SELECT * FROM reminders"
        if not include_done:
            query += " WHERE done = 0"
        query += " ORDER BY COALESCE(due_at, created_at) ASC"
        with self._connect() as conn:
            rows = conn.execute(query).fetchall()
        return [_row_to_reminder(r) for r in rows]

    def complete_reminder(self, reminder_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("UPDATE reminders SET done = 1 WHERE id = ?", (reminder_id,))
            return cur.rowcount > 0

    def list_due_reminders(self, now: Optional[float] = None) -> list[Reminder]:
        """Open reminders whose due time has passed and that we haven't alerted on yet."""
        now = time.time() if now is None else now
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM reminders
                   WHERE done = 0 AND notified = 0 AND due_at IS NOT NULL AND due_at <= ?
                   ORDER BY due_at ASC""",
                (now,),
            ).fetchall()
        return [_row_to_reminder(r) for r in rows]

    def mark_reminder_notified(self, reminder_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute("UPDATE reminders SET notified = 1 WHERE id = ?", (reminder_id,))
            return cur.rowcount > 0

    # -- Incidents -----------------------------------------------------
    def create_incident(
        self,
        description: str,
        diagnosis: Optional[str] = None,
        proposed_fix: Optional[str] = None,
        problem_key: Optional[str] = None,
    ) -> Incident:
        with self._connect() as conn:
            cur = conn.execute(
                """INSERT INTO incidents (description, diagnosis, proposed_fix, status, created_at, problem_key)
                   VALUES (?, ?, ?, 'open', ?, ?)""",
                (description, diagnosis, proposed_fix, time.time(), problem_key),
            )
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (cur.lastrowid,)).fetchone()
            return _row_to_incident(row)

    def get_incident(self, incident_id: int) -> Incident:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return _row_to_incident(row)

    def list_incidents(self, status: Optional[str] = None) -> list[Incident]:
        query = "SELECT * FROM incidents"
        params: tuple = ()
        if status:
            query += " WHERE status = ?"
            params = (status,)
        query += " ORDER BY created_at DESC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [_row_to_incident(r) for r in rows]

    # -- log scan positions --------------------------------------------
    def get_log_state(self, path: str) -> tuple[int, Optional[int]]:
        """Returns (offset, inode) for a watched log, or (0, None) if unseen."""
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM log_state WHERE path = ?", (path,)).fetchone()
        if row is None:
            return 0, None
        return row["offset"], row["inode"]

    def set_log_state(self, path: str, offset: int, inode: Optional[int]) -> None:
        with self._connect() as conn:
            conn.execute(
                """INSERT INTO log_state (path, offset, inode, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET offset = ?, inode = ?, updated_at = ?""",
                (path, offset, inode, time.time(), offset, inode, time.time()),
            )

    def resolve_incident(self, incident_id: int, status: str = "resolved") -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE incidents SET status = ?, resolved_at = ? WHERE id = ?",
                (status, time.time(), incident_id),
            )
            return cur.rowcount > 0


class ConversationStore:
    """Persists conversation turns so chat memory survives a restart.

    Rows are stored as primitives; the Msg <-> row mapping lives on Msg itself.
    """

    def __init__(self, storage: "Storage", conversation_id: str, keep_last: int = 500):
        self.storage = storage
        self.conversation_id = conversation_id
        self.keep_last = keep_last

    def append(self, row: dict) -> None:
        with self.storage._connect() as conn:
            conn.execute(
                """INSERT INTO conversation_messages
                   (conversation_id, role, content, tool_calls, tool_call_id, tool_name, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    self.conversation_id,
                    row["role"],
                    row["content"],
                    row["tool_calls"],
                    row["tool_call_id"],
                    row["tool_name"],
                    time.time(),
                ),
            )

    def load(self, limit: int) -> list[dict]:
        """Most recent `limit` rows, oldest first."""
        if limit <= 0:
            return []
        with self.storage._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM (
                       SELECT * FROM conversation_messages
                       WHERE conversation_id = ?
                       ORDER BY id DESC LIMIT ?
                   ) ORDER BY id ASC""",
                (self.conversation_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def prune(self) -> None:
        """Bound on-disk growth; the agent only ever reloads a recent window."""
        with self.storage._connect() as conn:
            conn.execute(
                """DELETE FROM conversation_messages
                   WHERE conversation_id = ? AND id NOT IN (
                       SELECT id FROM conversation_messages
                       WHERE conversation_id = ? ORDER BY id DESC LIMIT ?
                   )""",
                (self.conversation_id, self.conversation_id, self.keep_last),
            )

    def clear(self) -> int:
        with self.storage._connect() as conn:
            cur = conn.execute(
                "DELETE FROM conversation_messages WHERE conversation_id = ?",
                (self.conversation_id,),
            )
            return cur.rowcount


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the initial schema, for existing databases."""
    reminder_cols = {row["name"] for row in conn.execute("PRAGMA table_info(reminders)")}
    if "notified" not in reminder_cols:
        conn.execute("ALTER TABLE reminders ADD COLUMN notified INTEGER NOT NULL DEFAULT 0")

    incident_cols = {row["name"] for row in conn.execute("PRAGMA table_info(incidents)")}
    if "problem_key" not in incident_cols:
        conn.execute("ALTER TABLE incidents ADD COLUMN problem_key TEXT")


def _row_to_reminder(row: sqlite3.Row) -> Reminder:
    return Reminder(
        id=row["id"],
        text=row["text"],
        due_at=row["due_at"],
        created_at=row["created_at"],
        done=bool(row["done"]),
        notified=bool(row["notified"]),
    )


def _row_to_incident(row: sqlite3.Row) -> Incident:
    return Incident(
        id=row["id"],
        description=row["description"],
        diagnosis=row["diagnosis"],
        proposed_fix=row["proposed_fix"],
        status=row["status"],
        created_at=row["created_at"],
        resolved_at=row["resolved_at"],
        problem_key=row["problem_key"],
    )
