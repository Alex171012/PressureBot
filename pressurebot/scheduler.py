import logging
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from pressurebot.db import Database
from pressurebot.keyboards import manual_keyboard
from pressurebot.timeutils import UTC

logger = logging.getLogger(__name__)


class ReminderScheduler:
    def __init__(self, bot: Bot, database: Database, allowed_ids: frozenset[int]):
        self.bot = bot
        self.database = database
        self.allowed_ids = allowed_ids
        self._scheduler = AsyncIOScheduler(timezone=UTC)

    @property
    def running(self) -> bool:
        return self._scheduler.running

    @property
    def job_count(self) -> int:
        return len(self._scheduler.get_jobs())

    async def start(self) -> None:
        if not self._scheduler.running:
            self._scheduler.start()
        await self.resync()

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    async def resync(self) -> None:
        if not self._scheduler.running:
            return
        self._scheduler.remove_all_jobs()
        reminders = await self.database.list_all_reminders()
        for reminder, timezone_name in reminders:
            if reminder.user_id not in self.allowed_ids:
                continue
            hour, minute = (int(part) for part in reminder.local_time.split(":"))
            self._scheduler.add_job(
                self._send_reminder,
                trigger=CronTrigger(hour=hour, minute=minute, timezone=ZoneInfo(timezone_name)),
                args=(reminder.user_id, reminder.local_time),
                id=f"reminder:{reminder.id}",
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=60,
            )
        logger.info("Scheduled %d reminder jobs", self.job_count)

    async def _send_reminder(self, user_id: int, local_time: str) -> None:
        if user_id not in self.allowed_ids:
            return
        try:
            await self.bot.send_message(
                chat_id=user_id,
                text=(
                    f"🩺 Пора измерить давление ({local_time}).\n"
                    "После измерения отправьте фото тонометра "
                    "или введите показания вручную."
                ),
                reply_markup=manual_keyboard(),
            )
        except TelegramAPIError:
            logger.warning("Could not send reminder to user %s", user_id, exc_info=True)
