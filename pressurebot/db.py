import asyncio
import sqlite3
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path

import aiosqlite

from pressurebot.models import Measurement, PendingMeasurement, Reading, Reminder, User
from pressurebot.timeutils import as_utc, parse_datetime, serialize_datetime, utc_now

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    timezone TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    local_time TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, local_time)
);

CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    systolic INTEGER NOT NULL CHECK(systolic BETWEEN 50 AND 300),
    diastolic INTEGER NOT NULL CHECK(diastolic BETWEEN 20 AND 200),
    pulse INTEGER CHECK(pulse IS NULL OR pulse BETWEEN 20 AND 260),
    measured_at TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('photo', 'manual')),
    created_at TEXT NOT NULL,
    is_average INTEGER NOT NULL DEFAULT 0,
    sample_count INTEGER NOT NULL DEFAULT 1,
    window_started_at TEXT,
    window_ended_at TEXT,
    CHECK(systolic > diastolic)
);

CREATE INDEX IF NOT EXISTS idx_measurements_user_time
    ON measurements(user_id, measured_at);

CREATE TABLE IF NOT EXISTS pending_measurements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    systolic INTEGER NOT NULL CHECK(systolic BETWEEN 50 AND 300),
    diastolic INTEGER NOT NULL CHECK(diastolic BETWEEN 20 AND 200),
    pulse INTEGER CHECK(pulse IS NULL OR pulse BETWEEN 20 AND 260),
    measured_at TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('photo', 'manual')),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    CHECK(systolic > diastolic)
);

CREATE INDEX IF NOT EXISTS idx_pending_expiry ON pending_measurements(expires_at);
"""

_MEASUREMENT_COLUMNS = {
    "is_average": "INTEGER NOT NULL DEFAULT 0",
    "sample_count": "INTEGER NOT NULL DEFAULT 1",
    "window_started_at": "TEXT",
    "window_ended_at": "TEXT",
}


async def _migrate_measurements(connection: aiosqlite.Connection) -> None:
    cursor = await connection.execute("PRAGMA table_info(measurements)")
    rows = await cursor.fetchall()
    existing = {row["name"] for row in rows}
    for name, definition in _MEASUREMENT_COLUMNS.items():
        if name not in existing:
            await connection.execute(f"ALTER TABLE measurements ADD COLUMN {name} {definition}")


def _rounded_mean(values: Sequence[int]) -> int:
    """Round positive arithmetic means to the nearest integer, halves upward."""

    return int(sum(values) / len(values) + 0.5)


class Database:
    def __init__(self, path: Path):
        self.path = path

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[aiosqlite.Connection]:
        connection = await aiosqlite.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            await connection.execute("PRAGMA foreign_keys = ON")
            await connection.execute("PRAGMA busy_timeout = 5000")
            yield connection
        finally:
            await connection.close()

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        async with self._connection() as connection:
            await connection.execute("PRAGMA journal_mode = WAL")
            await connection.executescript(_SCHEMA)
            await _migrate_measurements(connection)
            await connection.commit()

    async def ensure_user(self, telegram_id: int, timezone_name: str) -> User:
        created_at = serialize_datetime(utc_now())
        async with self._connection() as connection:
            await connection.execute(
                """
                INSERT INTO users(telegram_id, timezone, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(telegram_id) DO NOTHING
                """,
                (telegram_id, timezone_name, created_at),
            )
            await connection.commit()
        user = await self.get_user(telegram_id)
        if user is None:  # pragma: no cover - protects against unexpected DB failures
            raise RuntimeError("User could not be created")
        return user

    async def get_user(self, telegram_id: int) -> User | None:
        async with self._connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)
            )
            row = await cursor.fetchone()
        return _user_from_row(row) if row is not None else None

    async def list_reminders(self, user_id: int) -> list[Reminder]:
        async with self._connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM reminders WHERE user_id = ? ORDER BY local_time", (user_id,)
            )
            rows = await cursor.fetchall()
        return [_reminder_from_row(row) for row in rows]

    async def list_all_reminders(self) -> list[tuple[Reminder, str]]:
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                SELECT r.*, u.timezone
                FROM reminders AS r
                JOIN users AS u ON u.telegram_id = r.user_id
                ORDER BY r.user_id, r.local_time
                """
            )
            rows = await cursor.fetchall()
        return [(_reminder_from_row(row), row["timezone"]) for row in rows]

    async def count_reminders(self, user_id: int) -> int:
        async with self._connection() as connection:
            cursor = await connection.execute(
                "SELECT COUNT(*) AS count FROM reminders WHERE user_id = ?", (user_id,)
            )
            row = await cursor.fetchone()
        return int(row["count"]) if row is not None else 0

    async def add_reminders(self, user_id: int, local_times: Sequence[str]) -> list[Reminder]:
        created_at = serialize_datetime(utc_now())
        added: list[Reminder] = []
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                for local_time in local_times:
                    cursor = await connection.execute(
                        """
                        INSERT INTO reminders(user_id, local_time, created_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(user_id, local_time) DO NOTHING
                        """,
                        (user_id, local_time, created_at),
                    )
                    if cursor.rowcount == 1:
                        added.append(
                            Reminder(
                                id=int(cursor.lastrowid),
                                user_id=user_id,
                                local_time=local_time,
                                created_at=parse_datetime(created_at),
                            )
                        )
                await connection.commit()
            except Exception:
                await connection.rollback()
                raise
        return added

    async def delete_reminder(self, reminder_id: int, user_id: int) -> Reminder | None:
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await connection.execute(
                    "SELECT * FROM reminders WHERE id = ? AND user_id = ?",
                    (reminder_id, user_id),
                )
                row = await cursor.fetchone()
                if row is None:
                    await connection.rollback()
                    return None
                await connection.execute(
                    "DELETE FROM reminders WHERE id = ? AND user_id = ?",
                    (reminder_id, user_id),
                )
                await connection.commit()
                return _reminder_from_row(row)
            except Exception:
                await connection.rollback()
                raise

    async def create_pending(
        self,
        user_id: int,
        reading: Reading,
        measured_at: datetime,
        source: str,
        ttl: timedelta,
    ) -> PendingMeasurement:
        created_at_dt = utc_now()
        created_at = serialize_datetime(created_at_dt)
        expires_at = serialize_datetime(created_at_dt + ttl)
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO pending_measurements(
                    user_id, systolic, diastolic, pulse, measured_at,
                    source, created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    reading.systolic,
                    reading.diastolic,
                    reading.pulse,
                    serialize_datetime(measured_at),
                    source,
                    created_at,
                    expires_at,
                ),
            )
            pending_id = int(cursor.lastrowid)
            await connection.commit()
        pending = await self.get_pending(pending_id, user_id)
        if pending is None:  # pragma: no cover - protects against unexpected DB failures
            raise RuntimeError("Pending measurement could not be created")
        return pending

    async def get_pending(self, pending_id: int, user_id: int) -> PendingMeasurement | None:
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                SELECT * FROM pending_measurements
                WHERE id = ? AND user_id = ? AND expires_at > ?
                """,
                (pending_id, user_id, serialize_datetime(utc_now())),
            )
            row = await cursor.fetchone()
        return _pending_from_row(row) if row is not None else None

    async def update_pending(
        self, pending_id: int, user_id: int, reading: Reading
    ) -> PendingMeasurement | None:
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE pending_measurements
                SET systolic = ?, diastolic = ?, pulse = ?
                WHERE id = ? AND user_id = ? AND expires_at > ?
                """,
                (
                    reading.systolic,
                    reading.diastolic,
                    reading.pulse,
                    pending_id,
                    user_id,
                    serialize_datetime(utc_now()),
                ),
            )
            await connection.commit()
            if cursor.rowcount != 1:
                return None
        return await self.get_pending(pending_id, user_id)

    async def delete_pending(self, pending_id: int, user_id: int) -> bool:
        async with self._connection() as connection:
            cursor = await connection.execute(
                "DELETE FROM pending_measurements WHERE id = ? AND user_id = ?",
                (pending_id, user_id),
            )
            await connection.commit()
            return cursor.rowcount == 1

    async def confirm_pending(self, pending_id: int, user_id: int) -> Measurement | None:
        confirmed_at_dt = utc_now()
        confirmed_at = serialize_datetime(confirmed_at_dt)
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await connection.execute(
                    """
                    SELECT * FROM pending_measurements
                    WHERE id = ? AND user_id = ? AND expires_at > ?
                    """,
                    (pending_id, user_id, confirmed_at),
                )
                row = await cursor.fetchone()
                if row is None:
                    await connection.rollback()
                    return None
                cursor = await connection.execute(
                    """
                    INSERT INTO measurements(
                        user_id, systolic, diastolic, pulse, measured_at, source, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        row["systolic"],
                        row["diastolic"],
                        row["pulse"],
                        row["measured_at"],
                        row["source"],
                        confirmed_at,
                    ),
                )
                measurement_id = int(cursor.lastrowid)
                await connection.execute(
                    "DELETE FROM pending_measurements WHERE id = ?", (pending_id,)
                )
                await connection.commit()
                return Measurement(
                    id=measurement_id,
                    user_id=user_id,
                    systolic=row["systolic"],
                    diastolic=row["diastolic"],
                    pulse=row["pulse"],
                    measured_at=parse_datetime(row["measured_at"]),
                    source=row["source"],
                    created_at=confirmed_at_dt,
                )
            except Exception:
                await connection.rollback()
                raise

    async def cleanup_expired_pending(self) -> int:
        async with self._connection() as connection:
            cursor = await connection.execute(
                "DELETE FROM pending_measurements WHERE expires_at <= ?",
                (serialize_datetime(utc_now()),),
            )
            await connection.commit()
            return cursor.rowcount

    async def add_measurement(
        self,
        user_id: int,
        reading: Reading,
        measured_at: datetime,
        source: str = "manual",
    ) -> Measurement:
        measured_at = as_utc(measured_at)
        created_at_dt = utc_now()
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                INSERT INTO measurements(
                    user_id, systolic, diastolic, pulse, measured_at, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    reading.systolic,
                    reading.diastolic,
                    reading.pulse,
                    serialize_datetime(measured_at),
                    source,
                    serialize_datetime(created_at_dt),
                ),
            )
            measurement_id = int(cursor.lastrowid)
            await connection.commit()
        return Measurement(
            id=measurement_id,
            user_id=user_id,
            systolic=reading.systolic,
            diastolic=reading.diastolic,
            pulse=reading.pulse,
            measured_at=measured_at,
            source=source,
            created_at=created_at_dt,
        )

    async def average_recent_measurements(
        self,
        user_id: int,
        window_minutes: int = 10,
        now: datetime | None = None,
    ) -> Measurement | None:
        """Average recent single measurements and replace them with one average row."""

        if window_minutes <= 0:
            raise ValueError("window_minutes must be positive")
        now_dt = as_utc(now or utc_now())
        since = now_dt - timedelta(minutes=window_minutes)
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await connection.execute(
                    """
                    SELECT * FROM measurements
                    WHERE user_id = ?
                      AND is_average = 0
                      AND measured_at >= ?
                      AND measured_at <= ?
                    ORDER BY measured_at, id
                    """,
                    (user_id, serialize_datetime(since), serialize_datetime(now_dt)),
                )
                rows = await cursor.fetchall()
                if not rows:
                    await connection.rollback()
                    return None

                pulse_values = [row["pulse"] for row in rows if row["pulse"] is not None]
                reading = Reading(
                    systolic=_rounded_mean([row["systolic"] for row in rows]),
                    diastolic=_rounded_mean([row["diastolic"] for row in rows]),
                    pulse=_rounded_mean(pulse_values) if pulse_values else None,
                )
                cursor = await connection.execute(
                    """
                    INSERT INTO measurements(
                        user_id, systolic, diastolic, pulse, measured_at, source,
                        created_at, is_average, sample_count,
                        window_started_at, window_ended_at
                    ) VALUES (?, ?, ?, ?, ?, 'manual', ?, 1, ?, ?, ?)
                    """,
                    (
                        user_id,
                        reading.systolic,
                        reading.diastolic,
                        reading.pulse,
                        serialize_datetime(now_dt),
                        serialize_datetime(now_dt),
                        len(rows),
                        serialize_datetime(since),
                        serialize_datetime(now_dt),
                    ),
                )
                average_id = int(cursor.lastrowid)
                placeholders = ",".join("?" for _ in rows)
                await connection.execute(
                    f"DELETE FROM measurements WHERE id IN ({placeholders}) AND user_id = ?",
                    [*(row["id"] for row in rows), user_id],
                )
                await connection.commit()
                return Measurement(
                    id=average_id,
                    user_id=user_id,
                    systolic=reading.systolic,
                    diastolic=reading.diastolic,
                    pulse=reading.pulse,
                    measured_at=now_dt,
                    source="manual",
                    created_at=now_dt,
                    is_average=True,
                    sample_count=len(rows),
                    window_started_at=since,
                    window_ended_at=now_dt,
                )
            except Exception:
                await connection.rollback()
                raise

    async def get_measurement(self, measurement_id: int, user_id: int) -> Measurement | None:
        async with self._connection() as connection:
            cursor = await connection.execute(
                "SELECT * FROM measurements WHERE id = ? AND user_id = ?",
                (measurement_id, user_id),
            )
            row = await cursor.fetchone()
        return _measurement_from_row(row) if row is not None else None

    async def list_measurements(self, user_id: int, limit: int = 10) -> list[Measurement]:
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                SELECT * FROM measurements
                WHERE user_id = ?
                ORDER BY measured_at DESC, id DESC
                LIMIT ?
                """,
                (user_id, limit),
            )
            rows = await cursor.fetchall()
        return [_measurement_from_row(row) for row in rows]

    async def list_measurements_since(self, user_id: int, since: datetime) -> list[Measurement]:
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                SELECT * FROM measurements
                WHERE user_id = ? AND measured_at >= ?
                ORDER BY measured_at, id
                """,
                (user_id, serialize_datetime(since)),
            )
            rows = await cursor.fetchall()
        return [_measurement_from_row(row) for row in rows]

    async def list_all_measurements(self, user_id: int) -> list[Measurement]:
        async with self._connection() as connection:
            cursor = await connection.execute(
                """
                SELECT * FROM measurements
                WHERE user_id = ?
                ORDER BY measured_at, id
                """,
                (user_id,),
            )
            rows = await cursor.fetchall()
        return [_measurement_from_row(row) for row in rows]

    async def delete_measurement(self, measurement_id: int, user_id: int) -> Measurement | None:
        async with self._connection() as connection:
            await connection.execute("BEGIN IMMEDIATE")
            try:
                cursor = await connection.execute(
                    "SELECT * FROM measurements WHERE id = ? AND user_id = ?",
                    (measurement_id, user_id),
                )
                row = await cursor.fetchone()
                if row is None:
                    await connection.rollback()
                    return None
                await connection.execute(
                    "DELETE FROM measurements WHERE id = ? AND user_id = ?",
                    (measurement_id, user_id),
                )
                await connection.commit()
                return _measurement_from_row(row)
            except Exception:
                await connection.rollback()
                raise

    async def create_backup(self, destination: Path) -> None:
        if destination.exists():
            raise FileExistsError(f"Backup already exists: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)

        def run_backup() -> None:
            source = sqlite3.connect(self.path)
            target = sqlite3.connect(destination)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()

        await asyncio.to_thread(run_backup)


def _user_from_row(row: sqlite3.Row) -> User:
    return User(
        telegram_id=row["telegram_id"],
        timezone=row["timezone"],
        created_at=parse_datetime(row["created_at"]),
    )


def _reminder_from_row(row: sqlite3.Row) -> Reminder:
    return Reminder(
        id=row["id"],
        user_id=row["user_id"],
        local_time=row["local_time"],
        created_at=parse_datetime(row["created_at"]),
    )


def _measurement_from_row(row: sqlite3.Row) -> Measurement:
    return Measurement(
        id=row["id"],
        user_id=row["user_id"],
        systolic=row["systolic"],
        diastolic=row["diastolic"],
        pulse=row["pulse"],
        measured_at=parse_datetime(row["measured_at"]),
        source=row["source"],
        created_at=parse_datetime(row["created_at"]),
        is_average=bool(row["is_average"]),
        sample_count=row["sample_count"],
        window_started_at=(
            parse_datetime(row["window_started_at"]) if row["window_started_at"] else None
        ),
        window_ended_at=(
            parse_datetime(row["window_ended_at"]) if row["window_ended_at"] else None
        ),
    )


def _pending_from_row(row: sqlite3.Row) -> PendingMeasurement:
    return PendingMeasurement(
        id=row["id"],
        user_id=row["user_id"],
        systolic=row["systolic"],
        diastolic=row["diastolic"],
        pulse=row["pulse"],
        measured_at=parse_datetime(row["measured_at"]),
        source=row["source"],
        created_at=parse_datetime(row["created_at"]),
        expires_at=parse_datetime(row["expires_at"]),
    )
