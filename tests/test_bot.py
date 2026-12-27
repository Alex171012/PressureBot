from io import BytesIO
from unittest.mock import AsyncMock, patch

from aiogram import Bot
from aiogram.types import CallbackQuery, File, Message, Update
from PIL import Image

from pressurebot.bot import create_dispatcher
from pressurebot.config import Settings
from pressurebot.db import Database
from pressurebot.models import Reading
from pressurebot.scheduler import ReminderScheduler


def message_update(update_id: int, user_id: int, text: str) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": update_id,
                "date": 1767225600,
                "chat": {"id": user_id, "type": "private", "first_name": "Test"},
                "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
                "text": text,
            },
        }
    )


def callback_update(update_id: int, user_id: int, data: str) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "callback_query": {
                "id": str(update_id),
                "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
                "message": {
                    "message_id": update_id,
                    "date": 1767225600,
                    "chat": {"id": user_id, "type": "private", "first_name": "Test"},
                    "text": "Choose an action",
                },
                "chat_instance": "test-chat-instance",
                "data": data,
            },
        }
    )


def photo_update(update_id: int, user_id: int, file_size: int) -> Update:
    return Update.model_validate(
        {
            "update_id": update_id,
            "message": {
                "message_id": update_id,
                "date": 1767225600,
                "chat": {"id": user_id, "type": "private", "first_name": "Test"},
                "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
                "photo": [
                    {
                        "file_id": "photo-file",
                        "file_unique_id": "photo-unique",
                        "width": 800,
                        "height": 600,
                        "file_size": file_size,
                    }
                ],
            },
        }
    )


async def test_dispatcher_end_to_end_flow_and_access_control(
    settings: Settings, database: Database
) -> None:
    bot = Bot(token="123456:test")
    scheduler = ReminderScheduler(bot, database, settings.allowed_ids)
    dispatcher = create_dispatcher(settings, database, scheduler)
    openrouter = AsyncMock()
    openrouter.recognize_jpeg.return_value = Reading(120, 80, 72)
    workflow = {
        "settings": settings,
        "database": database,
        "scheduler": scheduler,
        "openrouter": openrouter,
    }

    try:
        with patch.object(Message, "answer", new=AsyncMock()) as answer:
            await dispatcher.feed_update(bot, message_update(1, 123, "/start"), **workflow)
            assert answer.await_count == 1
        assert await database.get_user(123) is not None

        with (
            patch.object(Message, "answer", new=AsyncMock()) as answer,
            patch.object(CallbackQuery, "answer", new=AsyncMock()) as callback_answer,
        ):
            await dispatcher.feed_update(bot, callback_update(2, 123, "measure:photo"), **workflow)
            assert answer.await_count == 1
            assert callback_answer.await_count == 1

        with patch.object(Message, "answer", new=AsyncMock()) as answer:
            await dispatcher.feed_update(bot, message_update(3, 999, "/start"), **workflow)
            answer.assert_not_awaited()
        assert await database.get_user(999) is None

        with (
            patch.object(Message, "answer", new=AsyncMock()),
            patch.object(CallbackQuery, "answer", new=AsyncMock()),
        ):
            await dispatcher.feed_update(bot, callback_update(4, 123, "reminders:add"), **workflow)
            await dispatcher.feed_update(bot, message_update(5, 123, "08:00, 20:00"), **workflow)
        assert await database.count_reminders(123) == 2

        image_buffer = BytesIO()
        Image.new("RGB", (32, 32), "white").save(image_buffer, format="JPEG")
        image_bytes = image_buffer.getvalue()

        async def download(file_path, destination) -> None:
            destination.write(image_bytes)

        status = AsyncMock()
        with (
            patch.object(Message, "answer", new=AsyncMock(return_value=status)) as answer,
            patch.object(
                bot,
                "get_file",
                new=AsyncMock(
                    return_value=File(
                        file_id="photo-file",
                        file_unique_id="photo-unique",
                        file_path="photo.jpg",
                    )
                ),
            ),
            patch.object(bot, "download_file", new=AsyncMock(side_effect=download)),
        ):
            await dispatcher.feed_update(bot, photo_update(6, 123, len(image_bytes)), **workflow)

        openrouter.recognize_jpeg.assert_awaited_once()
        assert answer.await_count == 2
        status.delete.assert_awaited_once()
        pending = await database.get_pending(1, 123)
        assert pending is not None
        assert pending.systolic == 120
        assert pending.diastolic == 80
        assert pending.pulse == 72
        assert await database.list_measurements(123) == []

        with (
            patch.object(Message, "answer", new=AsyncMock()) as answer,
            patch.object(CallbackQuery, "answer", new=AsyncMock()) as callback_answer,
            patch.object(Message, "edit_reply_markup", new=AsyncMock()),
        ):
            await dispatcher.feed_update(
                bot,
                callback_update(7, 123, f"measure:confirm:{pending.id}"),
                **workflow,
            )
            assert answer.await_count == 1
            callback_answer.assert_awaited()
            markup = answer.await_args.kwargs["reply_markup"]
            assert markup.inline_keyboard[0][0].callback_data == "average:10"

        measurements = await database.list_measurements(123)
        assert len(measurements) == 1
        assert measurements[0].source == "photo"
        assert measurements[0].systolic == 120
        assert await database.get_pending(pending.id, 123) is None

        with (
            patch.object(Message, "answer", new=AsyncMock()) as answer,
            patch.object(CallbackQuery, "answer", new=AsyncMock()),
        ):
            await dispatcher.feed_update(bot, callback_update(8, 123, "average:10"), **workflow)
            assert answer.await_count == 1

        averaged = await database.list_all_measurements(123)
        assert len(averaged) == 1
        assert averaged[0].is_average is True
        assert averaged[0].sample_count == 1

        with patch.object(Message, "answer", new=AsyncMock()) as answer:
            await dispatcher.feed_update(bot, message_update(9, 123, "/average"), **workflow)
            assert answer.await_count == 1
        assert len(await database.list_all_measurements(123)) == 1
    finally:
        scheduler.shutdown()
        await bot.session.close()
