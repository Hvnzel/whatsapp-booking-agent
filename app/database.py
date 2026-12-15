import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

DATABASE_PATH = os.getenv("DATABASE_PATH", "booking.db")

BOOKING_COLUMNS = {"id", "client_name", "service", "booking_date", "time_slot", "status"}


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
