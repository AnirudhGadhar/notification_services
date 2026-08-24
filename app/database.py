"""
Lightweight SQLite persistence layer for tracking message/delivery state.

No ORM is used on purpose -- this service has one table and a handful of
queries, so raw sqlite3 keeps things simple and dependency-free.
"""
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

from app.settings import get_settings

_settings = get_settings()

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    message_id          TEXT PRIMARY KEY,
    channel              TEXT NOT NULL,
    contact              TEXT NOT NULL,
    message               TEXT NOT NULL,
    status                TEXT NOT NULL,
    provider              TEXT,
    provider_message_id   TEXT,
    error                 TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notification_requests (
    request_id           TEXT PRIMARY KEY,
    event_type            TEXT NOT NULL,
    ref                   TEXT,
    data_json              TEXT,
    created_at            TEXT NOT NULL,
    updated_at            TEXT NOT NULL
);
"""

# Columns added after the first release; applied idempotently on startup.
_MIGRATIONS = [
    "ALTER TABLE messages ADD COLUMN request_id TEXT",
]
_MIGRATION_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_messages_request_id ON messages(request_id)",
]


@contextmanager
def get_connection():
    conn = sqlite3.connect(_settings.DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with get_connection() as conn:
        for statement in filter(str.strip, SCHEMA.split(";")):
            conn.execute(statement)
        for statement in _MIGRATIONS + _MIGRATION_INDEXES:
            try:
                conn.execute(statement)
            except sqlite3.OperationalError:
                pass  # column/index already exists


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def create_message(
    message_id: str,
    channel: str,
    contact: str,
    message: str,
    status: str,
    request_id: Optional[str] = None,
) -> None:
    now = _now()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO messages
               (message_id, channel, contact, message, status, request_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (message_id, channel, contact, message, status, request_id, now, now),
        )


def create_request(request_id: str, event_type: str, ref: Optional[str], data_json: Optional[str]) -> None:
    now = _now()
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO notification_requests
               (request_id, event_type, ref, data_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (request_id, event_type, ref, data_json, now, now),
        )


def get_request(request_id: str) -> Optional[sqlite3.Row]:
    with get_connection() as conn:
        cur = conn.execute("SELECT * FROM notification_requests WHERE request_id = ?", (request_id,))
        return cur.fetchone()


def get_messages_by_request(request_id: str) -> list:
    with get_connection() as conn:
        cur = conn.execute(
            "SELECT * FROM messages WHERE request_id = ? ORDER BY created_at, message_id",
            (request_id,),
        )
        return cur.fetchall()


def update_status(
    message_id: str,
    status: str,
    provider: Optional[str] = None,
    provider_message_id: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    with get_connection() as conn:
        conn.execute(
            """UPDATE messages
               SET status = ?, provider = COALESCE(?, provider),
                   provider_message_id = COALESCE(?, provider_message_id),
                   error = ?, updated_at = ?
               WHERE message_id = ?""",
            (status, provider, provider_message_id, error, _now(), message_id),
        )


def get_message(message_id: str) -> Optional[sqlite3.Row]:
    with get_connection() as conn:
        cur = conn.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,))
        return cur.fetchone()




