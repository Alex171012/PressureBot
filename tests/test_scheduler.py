from pressurebot.db import Database
from pressurebot.scheduler import ReminderScheduler


class FakeBot:
    def __init__(self) -> None:
        self.messages = []

    async def send_message(self, **kwargs) -> None:
        self.messages.append(kwargs)


async def test_scheduler_syncs_jobs_and_checks_allowlist(database: Database) -> None:
    await database.ensure_user(123, "Europe/Moscow")
    await database.ensure_user(456, "Europe/Moscow")
    added = await database.add_reminders(123, ["04:17"])
    await database.add_reminders(456, ["04:18"])
    bot = FakeBot()
    scheduler = ReminderScheduler(bot, database, frozenset({123}))  # type: ignore[arg-type]

    await scheduler.start()
    try:
        assert scheduler.job_count == 1
        job = scheduler._scheduler.get_jobs()[0]
        assert str(job.trigger.timezone) == "Europe/Moscow"

        await scheduler._send_reminder(123, "04:17")
        await scheduler._send_reminder(456, "04:18")
        assert len(bot.messages) == 1
        assert bot.messages[0]["chat_id"] == 123

        await database.delete_reminder(added[0].id, 123)
        await scheduler.resync()
        assert scheduler.job_count == 0
    finally:
        scheduler.shutdown()
