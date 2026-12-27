import sqlite3
from datetime import datetime, timedelta

import pytest

from pressurebot.db import Database
from pressurebot.models import Reading
from pressurebot.timeutils import UTC, utc_now


async def test_reminders_are_unique_and_owner_scoped(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    await database.ensure_user(456, "Europe/Moscow")

    added = await database.add_reminders(123, ["08:00", "20:30"])
    assert [item.local_time for item in added] == ["08:00", "20:30"]
    assert await database.add_reminders(123, ["08:00"]) == []
    assert await database.count_reminders(123) == 2

    assert await database.delete_reminder(added[0].id, 456) is None
    deleted = await database.delete_reminder(added[0].id, 123)
    assert deleted is not None
    assert deleted.local_time == "08:00"
    assert await database.count_reminders(123) == 1


async def test_pending_measurement_is_saved_only_once(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    measured_at = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    pending = await database.create_pending(
        123,
        Reading(120, 80, 72),
        measured_at,
        "photo",
        timedelta(hours=1),
    )
    assert await database.list_measurements(123) == []

    updated = await database.update_pending(pending.id, 123, Reading(125, 85, 70))
    assert updated is not None
    assert updated.systolic == 125

    assert await database.confirm_pending(pending.id, 456) is None
    confirmed = await database.confirm_pending(pending.id, 123)
    assert confirmed is not None
    assert confirmed.systolic == 125
    assert confirmed.diastolic == 85
    assert confirmed.pulse == 70
    assert confirmed.measured_at == measured_at
    assert confirmed.source == "photo"

    assert await database.confirm_pending(pending.id, 123) is None
    measurements = await database.list_measurements(123)
    assert len(measurements) == 1


async def test_expired_pending_measurement_cannot_be_confirmed(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    pending = await database.create_pending(
        123,
        Reading(120, 80, 72),
        utc_now(),
        "photo",
        timedelta(hours=1),
    )
    with sqlite3.connect(database.path) as connection:
        connection.execute(
            "UPDATE pending_measurements SET expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", pending.id),
        )

    assert await database.get_pending(pending.id, 123) is None
    assert await database.confirm_pending(pending.id, 123) is None
    assert await database.list_measurements(123) == []


async def test_measurement_queries_and_delete_are_owner_scoped(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    await database.ensure_user(456, "Europe/Moscow")
    first = await database.add_measurement(
        123,
        Reading(120, 80, 72),
        datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )
    await database.add_measurement(
        123,
        Reading(130, 85, 75),
        datetime(2026, 1, 2, 8, 0, tzinfo=UTC),
    )

    recent = await database.list_measurements_since(123, datetime(2026, 1, 1, 12, 0, tzinfo=UTC))
    assert len(recent) == 1
    assert recent[0].systolic == 130
    assert await database.delete_measurement(first.id, 456) is None
    assert await database.delete_measurement(first.id, 123) is not None
    assert len(await database.list_all_measurements(123)) == 1


async def test_backup_contains_committed_measurements(database: Database, tmp_path) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    await database.add_measurement(123, Reading(120, 80, 72), utc_now())
    destination = tmp_path / "backup.db"

    await database.create_backup(destination)

    with sqlite3.connect(destination) as connection:
        count = connection.execute("SELECT COUNT(*) FROM measurements").fetchone()[0]
    assert count == 1
    with pytest.raises(FileExistsError):
        await database.create_backup(destination)
