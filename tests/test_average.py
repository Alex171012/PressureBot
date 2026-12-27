import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from pressurebot.db import Database
from pressurebot.formatting import format_reading
from pressurebot.models import Reading
from pressurebot.timeutils import UTC


async def test_average_replaces_only_recent_single_measurements(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    now = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    older = await database.add_measurement(
        123, Reading(200, 120, 100), now - timedelta(minutes=11), "manual"
    )
    first = await database.add_measurement(
        123, Reading(120, 80, 70), now - timedelta(minutes=9), "photo"
    )
    second = await database.add_measurement(
        123, Reading(121, 81, 80), now - timedelta(minutes=5), "manual"
    )
    third = await database.add_measurement(
        123, Reading(130, 90, None), now - timedelta(minutes=1), "photo"
    )

    average = await database.average_recent_measurements(123, now=now)

    assert average is not None
    assert average.systolic == 124
    assert average.diastolic == 84
    assert average.pulse == 75
    assert average.is_average is True
    assert average.sample_count == 3
    assert average.measured_at == now
    assert average.window_started_at == now - timedelta(minutes=10)
    assert average.window_ended_at == now

    remaining = await database.list_all_measurements(123)
    assert {item.id for item in remaining} == {older.id, average.id}
    assert first.id not in {item.id for item in remaining}
    assert second.id not in {item.id for item in remaining}
    assert third.id not in {item.id for item in remaining}

    assert await database.average_recent_measurements(123, now=now + timedelta(minutes=1)) is None
    assert "среднее за 10 минут" in format_reading(average, "Europe/Moscow")


async def test_average_rounds_halves_up_and_allows_missing_pulse(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    now = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    await database.add_measurement(123, Reading(120, 80, None), now - timedelta(minutes=2))
    await database.add_measurement(123, Reading(121, 81, None), now - timedelta(minutes=1))

    average = await database.average_recent_measurements(123, now=now)

    assert average is not None
    assert average.systolic == 121
    assert average.diastolic == 81
    assert average.pulse is None
    assert average.sample_count == 2


async def test_average_is_owner_scoped_and_handles_no_measurements(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    await database.ensure_user(456, "Europe/Moscow")
    now = datetime(2026, 12, 27, 12, 0, tzinfo=UTC)
    assert await database.average_recent_measurements(456, now=now) is None

    measurement = await database.add_measurement(123, Reading(120, 80, 70), now)

    assert await database.average_recent_measurements(456, now=now) is None
    assert await database.get_measurement(measurement.id, 123) is not None


async def test_initialize_migrates_existing_measurement_table(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE users (
                telegram_id INTEGER PRIMARY KEY,
                timezone TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE measurements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                systolic INTEGER NOT NULL,
                diastolic INTEGER NOT NULL,
                pulse INTEGER,
                measured_at TEXT NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO users VALUES (123, 'Europe/Moscow', '2026-01-01T00:00:00+00:00');
            INSERT INTO measurements(
                user_id, systolic, diastolic, pulse, measured_at, source, created_at
            ) VALUES (
                123, 120, 80, 70, '2026-01-01T00:00:00+00:00',
                'manual', '2026-01-01T00:00:00+00:00'
            );
            """
        )

    database = Database(path)
    await database.initialize()
    measurements = await database.list_all_measurements(123)

    assert len(measurements) == 1
    assert measurements[0].is_average is False
    assert measurements[0].sample_count == 1
    assert measurements[0].window_started_at is None
