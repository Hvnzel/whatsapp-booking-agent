import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

DATABASE_PATH = os.getenv("DATABASE_PATH", "booking.db")

BOOKING_COLUMNS = {"id", "client_name", "service", "booking_date", "time_slot", "status"}

CHAT_ROLES = ("user", "assistant")
DEFAULT_HISTORY_LIMIT = 12


def get_connection() -> sqlite3.Connection:
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    return connection


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    connection = get_connection()
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _migrate_legacy_bookings(connection: sqlite3.Connection) -> None:
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(bookings)")}
    if columns and not BOOKING_COLUMNS.issubset(columns):
        connection.execute("DROP TABLE IF EXISTS bookings_legacy")
        connection.execute("ALTER TABLE bookings RENAME TO bookings_legacy")


def init_db() -> None:
    with get_db() as connection:
        _migrate_legacy_bookings(connection)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                client_name TEXT NOT NULL,
                service TEXT NOT NULL,
                booking_date TEXT NOT NULL,
                time_slot TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'confirmed'
            )
            """
        )
        connection.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_bookings_confirmed_slot
            ON bookings (booking_date, time_slot)
            WHERE status = 'confirmed'
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages (session_id, id)"
        )


def get_booked_slots(booking_date: str) -> set[str]:
    with get_db() as connection:
        rows = connection.execute(
            "SELECT time_slot FROM bookings WHERE booking_date = ? AND status = 'confirmed'",
            (booking_date,),
        ).fetchall()
    return {row["time_slot"] for row in rows}


def save_chat_message(session_id: str, role: str, content: str) -> None:
    if role not in CHAT_ROLES:
        raise ValueError(f"rol no válido: {role}")
    with get_db() as connection:
        connection.execute(
            "INSERT INTO chat_messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, datetime.now().isoformat(timespec="seconds")),
        )


def get_recent_messages(session_id: str, limit: int = DEFAULT_HISTORY_LIMIT) -> list[dict[str, str]]:
    with get_db() as connection:
        rows = connection.execute(
            "SELECT role, content, created_at FROM chat_messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
            (session_id, limit),
        ).fetchall()
    return [dict(row) for row in reversed(rows)]


def clear_chat_history(session_id: str) -> int:
    with get_db() as connection:
        cursor = connection.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
    return cursor.rowcount
