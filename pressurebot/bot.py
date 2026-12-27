import asyncio
import logging
import tempfile
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    Message,
)

from pressurebot import keyboards
from pressurebot.charts import create_chart
from pressurebot.config import Settings
from pressurebot.db import Database
from pressurebot.formatting import format_reading, measurements_csv
from pressurebot.images import ImageProcessingError, prepare_jpeg
from pressurebot.middleware import PrivateAllowedUserMiddleware
from pressurebot.models import PendingMeasurement, User
from pressurebot.openrouter import OpenRouterClient, RecognitionError
from pressurebot.parsing import parse_reading_text, parse_reminder_times
from pressurebot.scheduler import ReminderScheduler
from pressurebot.states import MeasurementForm, ReminderForm
from pressurebot.timeutils import utc_now

logger = logging.getLogger(__name__)
router = Router()

_HELP_TEXT = (
    "Я помогу не забыть измерить давление и сохранить показания.\n\n"
    "📷 Отправьте фото тонометра — я распознаю цифры и попрошу подтвердить их.\n"
    "✏️ Или введите показания вручную: 120/80 72 (пульс необязателен).\n\n"
    "/reminders — времена напоминаний\n"
    "/history — последние показания\n"
    "/average — среднее за последние 10 минут\n"
    "/graph — график за 7, 30 или 90 дней\n"
    "/export — выгрузить все показания в CSV\n"
    "/backup — получить резервную копию базы\n"
    "/cancel — отменить текущий ввод\n\n"
    "Я не ставлю диагнозы и не интерпретирую показатели. "
    "Перед сохранением всегда проверяйте цифры."
)


@router.message(CommandStart())
@router.message(Command("help"))
async def start_or_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(_HELP_TEXT)


@router.message(Command("cancel"))
async def cancel_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Текущий ввод отменён.")


@router.message(Command("reminders"))
async def reminders_command(
    message: Message, state: FSMContext, db_user: User, database: Database
) -> None:
    await state.clear()
    reminders = await database.list_reminders(db_user.telegram_id)
    if reminders:
        lines = "\n".join(f"• {reminder.local_time}" for reminder in reminders)
        text = f"Ваши напоминания ({db_user.timezone}):\n{lines}"
    else:
        text = f"Напоминаний пока нет. Часовой пояс: {db_user.timezone}."
    await message.answer(text, reply_markup=keyboards.reminders_keyboard(bool(reminders)))


@router.message(Command("history"))
async def history_command(
    message: Message, state: FSMContext, db_user: User, database: Database
) -> None:
    await state.clear()
    measurements = await database.list_measurements(db_user.telegram_id, limit=10)
    if not measurements:
        await message.answer("Показания пока не сохранены. Отправьте фото или введите их вручную.")
        return

    await message.answer("Последние показания:")
    for measurement in measurements:
        await message.answer(
            format_reading(measurement, db_user.timezone),
            reply_markup=keyboards.measurement_delete_keyboard(measurement.id),
        )


@router.message(Command("average"))
@router.message(Command("avg"))
async def average_command(
    message: Message, state: FSMContext, db_user: User, database: Database
) -> None:
    await state.clear()
    await _answer_with_average(message, db_user, database)


@router.callback_query(F.data == "average:10")
async def average_callback(callback: CallbackQuery, db_user: User, database: Database) -> None:
    await callback.answer("Считаю среднее…")
    target = _callback_message(callback)
    if target is not None:
        await _answer_with_average(target, db_user, database)


@router.message(Command("graph"))
async def graph_command(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(
        "Выберите период для графика:",
        reply_markup=keyboards.graph_period_keyboard(),
    )


@router.message(Command("export"))
async def export_command(
    message: Message, state: FSMContext, db_user: User, database: Database
) -> None:
    await state.clear()
    measurements = await database.list_all_measurements(db_user.telegram_id)
    if not measurements:
        await message.answer("Показания пока не сохранены — выгружать нечего.")
        return
    content = measurements_csv(measurements, db_user.timezone)
    await message.answer_document(
        BufferedInputFile(content, filename="pressure-readings.csv"),
        caption=f"Всего записей: {len(measurements)}",
    )


@router.message(Command("backup"))
async def backup_command(message: Message, state: FSMContext, database: Database) -> None:
    await state.clear()
    backup_path = Path(tempfile.gettempdir()) / f"pressurebot-{uuid4().hex}.db"
    try:
        await database.create_backup(backup_path)
        content = await asyncio.to_thread(backup_path.read_bytes)
        await message.answer_document(
            BufferedInputFile(content, filename="pressurebot-backup.db"),
            caption="Резервная копия SQLite. Храните её в надёжном месте.",
        )
    finally:
        backup_path.unlink(missing_ok=True)


@router.callback_query(F.data == "state:cancel")
async def cancel_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Отменено")
    target = _callback_message(callback)
    if target is not None:
        await target.answer("Действие отменено.")


@router.callback_query(F.data == "reminders:add")
async def add_reminder_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(ReminderForm.add)
    await callback.answer()
    target = _callback_message(callback)
    if target is not None:
        await target.answer(
            "Введите одно или несколько времён через запятую или пробел.\n"
            "Например: 08:00, 14:30, 20:00",
            reply_markup=keyboards.cancel_keyboard(),
        )


@router.message(ReminderForm.add)
async def add_reminders_message(
    message: Message,
    state: FSMContext,
    db_user: User,
    database: Database,
    scheduler: ReminderScheduler,
    settings: Settings,
) -> None:
    try:
        requested_times = parse_reminder_times(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return

    existing = await database.list_reminders(db_user.telegram_id)
    existing_times = {reminder.local_time for reminder in existing}
    new_times = [value for value in requested_times if value not in existing_times]
    duplicates = [value for value in requested_times if value in existing_times]
    if len(existing) + len(new_times) > settings.max_reminders_per_user:
        await message.answer(
            f"Можно сохранить не более {settings.max_reminders_per_user} напоминаний."
        )
        return

    added = await database.add_reminders(db_user.telegram_id, new_times)
    if added:
        await scheduler.resync()
    await state.clear()

    lines: list[str] = []
    if added:
        lines.append("Добавлено: " + ", ".join(item.local_time for item in added))
    if duplicates:
        lines.append("Уже было: " + ", ".join(duplicates))
    if not lines:
        lines.append("Изменений нет.")
    await message.answer(
        "\n".join(lines),
        reply_markup=keyboards.reminders_keyboard(bool(existing) or bool(added)),
    )


@router.callback_query(F.data == "reminders:delete")
async def delete_reminders_callback(
    callback: CallbackQuery, db_user: User, database: Database
) -> None:
    await callback.answer()
    target = _callback_message(callback)
    if target is None:
        return
    reminders = await database.list_reminders(db_user.telegram_id)
    if not reminders:
        await target.answer("Напоминаний нет.")
        return
    await target.answer(
        "Выберите время, которое нужно удалить:",
        reply_markup=keyboards.reminder_delete_keyboard(reminders),
    )


@router.callback_query(F.data.startswith("reminder:delete:"))
async def delete_reminder_callback(
    callback: CallbackQuery,
    db_user: User,
    database: Database,
    scheduler: ReminderScheduler,
) -> None:
    try:
        reminder_id = _callback_id(callback, "reminder:delete:")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    deleted = await database.delete_reminder(reminder_id, db_user.telegram_id)
    if deleted is None:
        await callback.answer("Напоминание уже удалено", show_alert=True)
        return
    await scheduler.resync()
    await callback.answer("Напоминание удалено")
    target = _callback_message(callback)
    if target is not None:
        await target.edit_text(f"Напоминание {deleted.local_time} удалено.")


@router.callback_query(F.data == "measure:manual")
async def manual_measurement_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(MeasurementForm.manual)
    await callback.answer()
    target = _callback_message(callback)
    if target is not None:
        await target.answer(
            "Введите показания в формате 120/80 72 или 120/80.\nВремя измерения будет текущим.",
            reply_markup=keyboards.cancel_keyboard(),
        )


@router.message(MeasurementForm.manual)
async def manual_measurement_message(
    message: Message, state: FSMContext, db_user: User, database: Database
) -> None:
    try:
        reading = parse_reading_text(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return
    measurement = await database.add_measurement(
        db_user.telegram_id, reading, measured_at=utc_now(), source="manual"
    )
    await state.clear()
    await message.answer(
        "Показания сохранены:\n\n"
        + format_reading(measurement, db_user.timezone)
        + "\n\nОтправьте новое фото для следующего измерения "
        "или нажмите «Взять за 10 минут», если закончили.",
        reply_markup=keyboards.average_keyboard(),
    )


@router.callback_query(F.data.startswith("measure:edit:"))
async def edit_measurement_callback(
    callback: CallbackQuery, state: FSMContext, db_user: User, database: Database
) -> None:
    try:
        pending_id = _callback_id(callback, "measure:edit:")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    pending = await database.get_pending(pending_id, db_user.telegram_id)
    if pending is None:
        await callback.answer("Черновик устарел. Отправьте фото ещё раз.", show_alert=True)
        return

    await state.set_state(MeasurementForm.edit)
    await state.update_data(pending_id=pending_id)
    await callback.answer()
    target = _callback_message(callback)
    if target is not None:
        await target.answer(
            "Введите правильные значения: 120/80 72 или 120/80.\nВремя измерения не изменится.",
            reply_markup=keyboards.cancel_keyboard(),
        )


@router.message(MeasurementForm.edit)
async def edit_measurement_message(
    message: Message, state: FSMContext, db_user: User, database: Database
) -> None:
    data = await state.get_data()
    pending_id = data.get("pending_id")
    if not isinstance(pending_id, int):
        await state.clear()
        await message.answer("Черновик не найден. Отправьте фото ещё раз.")
        return
    try:
        reading = parse_reading_text(message.text or "")
    except ValueError as exc:
        await message.answer(str(exc))
        return

    pending = await database.update_pending(pending_id, db_user.telegram_id, reading)
    await state.clear()
    if pending is None:
        await message.answer("Черновик устарел. Отправьте фото ещё раз.")
        return
    await message.answer(
        "Проверьте исправленные показания:\n\n"
        + format_reading(pending, db_user.timezone)
        + "\n\nСохранить?",
        reply_markup=keyboards.confirmation_keyboard(pending.id),
    )


@router.callback_query(F.data.startswith("measure:confirm:"))
async def confirm_measurement_callback(
    callback: CallbackQuery, db_user: User, database: Database
) -> None:
    try:
        pending_id = _callback_id(callback, "measure:confirm:")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    measurement = await database.confirm_pending(pending_id, db_user.telegram_id)
    if measurement is None:
        await callback.answer("Черновик устарел или уже сохранён", show_alert=True)
        return

    await callback.answer("Сохранено")
    await _remove_callback_keyboard(callback)
    target = _callback_message(callback)
    if target is not None:
        await target.answer(
            "Показания сохранены:\n\n"
            + format_reading(measurement, db_user.timezone)
            + "\n\nОтправьте новое фото для следующего измерения "
            "или нажмите «Взять за 10 минут», если закончили.",
            reply_markup=keyboards.average_keyboard(),
        )


@router.callback_query(F.data.startswith("measure:retry:"))
async def retry_measurement_callback(
    callback: CallbackQuery, state: FSMContext, db_user: User, database: Database
) -> None:
    try:
        pending_id = _callback_id(callback, "measure:retry:")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    await database.delete_pending(pending_id, db_user.telegram_id)
    await state.clear()
    await callback.answer()
    await _remove_callback_keyboard(callback)
    target = _callback_message(callback)
    if target is not None:
        await target.answer("Отправьте новое фото тонометра.")


@router.callback_query(F.data.startswith("measure:cancel:"))
async def cancel_measurement_callback(
    callback: CallbackQuery, state: FSMContext, db_user: User, database: Database
) -> None:
    try:
        pending_id = _callback_id(callback, "measure:cancel:")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    await database.delete_pending(pending_id, db_user.telegram_id)
    await state.clear()
    await callback.answer("Отменено")
    await _remove_callback_keyboard(callback)


@router.callback_query(F.data == "measure:photo")
async def photo_prompt_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    target = _callback_message(callback)
    if target is not None:
        await target.answer("Отправьте фото так, чтобы все цифры были видны без бликов.")


@router.message(F.photo)
async def photo_message(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db_user: User,
    database: Database,
    settings: Settings,
    openrouter: OpenRouterClient,
) -> None:
    await state.clear()
    photo = message.photo[-1]
    await _process_image(
        message,
        file_id=photo.file_id,
        file_size=photo.file_size,
        bot=bot,
        db_user=db_user,
        database=database,
        settings=settings,
        openrouter=openrouter,
    )


@router.message(F.document)
async def document_message(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db_user: User,
    database: Database,
    settings: Settings,
    openrouter: OpenRouterClient,
) -> None:
    await state.clear()
    document = message.document
    if document is None:
        return
    if not document.mime_type or not document.mime_type.startswith("image/"):
        await message.answer("Пришлите фотографию тонометра как фото или файл изображения.")
        return
    await _process_image(
        message,
        file_id=document.file_id,
        file_size=document.file_size,
        bot=bot,
        db_user=db_user,
        database=database,
        settings=settings,
        openrouter=openrouter,
    )


@router.callback_query(F.data.startswith("history:delete:"))
async def delete_history_callback(
    callback: CallbackQuery, db_user: User, database: Database
) -> None:
    try:
        measurement_id = _callback_id(callback, "history:delete:")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    measurement = await database.get_measurement(measurement_id, db_user.telegram_id)
    if measurement is None:
        await callback.answer("Запись уже удалена", show_alert=True)
        return
    await callback.answer()
    target = _callback_message(callback)
    if target is not None:
        await target.answer(
            "Удалить эту запись?\n\n" + format_reading(measurement, db_user.timezone),
            reply_markup=keyboards.measurement_delete_confirmation_keyboard(measurement.id),
        )


@router.callback_query(F.data.startswith("history:confirm:"))
async def confirm_delete_history_callback(
    callback: CallbackQuery, db_user: User, database: Database
) -> None:
    try:
        measurement_id = _callback_id(callback, "history:confirm:")
    except ValueError:
        await callback.answer("Некорректное действие", show_alert=True)
        return
    deleted = await database.delete_measurement(measurement_id, db_user.telegram_id)
    if deleted is None:
        await callback.answer("Запись уже удалена", show_alert=True)
        return
    await callback.answer("Запись удалена")
    target = _callback_message(callback)
    if target is not None:
        await target.edit_text("Запись удалена из истории и графиков.")


@router.callback_query(F.data.startswith("history:cancel:"))
async def cancel_delete_history_callback(callback: CallbackQuery) -> None:
    await callback.answer("Отменено")
    target = _callback_message(callback)
    if target is not None:
        await target.edit_text("Удаление отменено.")


@router.callback_query(F.data.startswith("graph:"))
async def graph_callback(callback: CallbackQuery, db_user: User, database: Database) -> None:
    try:
        days = _callback_id(callback, "graph:")
        if days not in {7, 30, 90}:
            raise ValueError
    except ValueError:
        await callback.answer("Некорректный период", show_alert=True)
        return

    await callback.answer("Строю график…")
    target = _callback_message(callback)
    if target is None:
        return
    since = datetime.now(ZoneInfo(db_user.timezone)) - timedelta(days=days)
    measurements = await database.list_measurements_since(db_user.telegram_id, since)
    if not measurements:
        await target.answer(f"За последние {days} дн. нет сохранённых показаний.")
        return
    try:
        chart = await asyncio.to_thread(create_chart, measurements, db_user.timezone, days)
    except Exception:
        logger.exception("Could not create chart")
        await target.answer("Не удалось построить график. Попробуйте ещё раз.")
        return
    await target.answer_photo(
        BufferedInputFile(chart, filename=f"pressure-{days}-days.png"),
        caption=f"Показаний за период: {len(measurements)}",
    )


@router.message(F.text)
async def unknown_text(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Я понимаю фото тонометра и команды. Откройте /help для списка команд.")


async def _answer_with_average(message: Message, db_user: User, database: Database) -> None:
    average = await database.average_recent_measurements(db_user.telegram_id, window_minutes=10)
    if average is None:
        await message.answer(
            "За последние 10 минут нет новых подтверждённых измерений. "
            "Отправьте фото или введите значения вручную.",
            reply_markup=keyboards.manual_keyboard(),
        )
        return
    await message.answer(
        "📊 В историю добавлено среднее за последние 10 минут:\n\n"
        + format_reading(average, db_user.timezone)
        + "\n\nИсходные измерения удалены. Повторное усреднение без новых измерений "
        "не выполнится."
    )


async def _process_image(
    message: Message,
    *,
    file_id: str,
    file_size: int | None,
    bot: Bot,
    db_user: User,
    database: Database,
    settings: Settings,
    openrouter: OpenRouterClient,
) -> None:
    if file_size is not None and file_size > settings.max_image_size_bytes:
        await message.answer("Файл слишком большой. Отправьте фотографию меньшего размера.")
        return

    received_at = utc_now()
    status = await message.answer("Распознаю показания…")
    pending: PendingMeasurement | None = None
    failed = False
    try:
        telegram_file = await bot.get_file(file_id)
        if telegram_file.file_path is None:
            raise ImageProcessingError("Telegram did not return a file path")
        with BytesIO() as source:
            await bot.download_file(telegram_file.file_path, destination=source)
            source_bytes = source.getvalue()
        if len(source_bytes) > settings.max_image_size_bytes:
            raise ImageProcessingError("File is too large")
        jpeg = await asyncio.to_thread(prepare_jpeg, source_bytes, settings.max_image_dimension)
        reading = await openrouter.recognize_jpeg(jpeg)
        pending = await database.create_pending(
            db_user.telegram_id,
            reading,
            measured_at=received_at,
            source="photo",
            ttl=timedelta(hours=settings.pending_ttl_hours),
        )
    except (RecognitionError, ImageProcessingError) as exc:
        failed = True
        logger.warning("Recognition failed for user %s: %s", db_user.telegram_id, exc)
    except TelegramAPIError:
        failed = True
        logger.exception("Telegram file download failed")
    except Exception:
        failed = True
        logger.exception("Unexpected photo processing failure")
    finally:
        try:
            await status.delete()
        except TelegramAPIError:
            pass

    if failed or pending is None:
        await message.answer(
            "Не удалось распознать показания. Проверьте, что цифры видны целиком "
            "и без бликов, затем попробуйте ещё раз или введите их вручную.",
            reply_markup=keyboards.recognition_error_keyboard(),
        )
        return

    await message.answer(
        "Проверьте распознанные показания:\n\n"
        + format_reading(pending, db_user.timezone)
        + "\n\nСохранить?",
        reply_markup=keyboards.confirmation_keyboard(pending.id),
    )


def create_dispatcher(
    settings: Settings, database: Database, scheduler: ReminderScheduler
) -> Dispatcher:
    dispatcher = Dispatcher(storage=MemoryStorage())
    auth = PrivateAllowedUserMiddleware(settings.allowed_ids, database, settings.timezone)
    dispatcher.message.outer_middleware(auth)
    dispatcher.callback_query.outer_middleware(auth)
    dispatcher.include_router(router)
    dispatcher.startup.register(_on_startup)
    dispatcher.shutdown.register(_on_shutdown)
    return dispatcher


async def _on_startup(bot: Bot, database: Database, scheduler: ReminderScheduler) -> None:
    await database.initialize()
    await database.cleanup_expired_pending()
    await scheduler.start()
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Инструкция"),
                BotCommand(command="reminders", description="Напоминания"),
                BotCommand(command="history", description="Последние показания"),
                BotCommand(command="average", description="Среднее за 10 минут"),
                BotCommand(command="graph", description="График показаний"),
                BotCommand(command="export", description="Экспорт CSV"),
                BotCommand(command="backup", description="Резервная копия"),
                BotCommand(command="help", description="Помощь"),
            ]
        )
    except TelegramAPIError:
        logger.warning("Could not set Telegram command menu", exc_info=True)


async def _on_shutdown(scheduler: ReminderScheduler) -> None:
    scheduler.shutdown()


async def run(settings: Settings) -> None:
    bot = Bot(token=settings.telegram_bot_token.get_secret_value())
    database = Database(settings.database_path)
    scheduler = ReminderScheduler(bot, database, settings.allowed_ids)
    openrouter = OpenRouterClient(
        api_key=settings.openrouter_api_key.get_secret_value(),
        model=settings.openrouter_model,
        base_url=settings.openrouter_base_url,
        timeout_seconds=settings.openrouter_timeout_seconds,
        max_tokens=settings.openrouter_max_tokens,
        app_url=settings.app_url,
    )
    dispatcher = create_dispatcher(settings, database, scheduler)
    try:
        await dispatcher.start_polling(
            bot,
            settings=settings,
            database=database,
            scheduler=scheduler,
            openrouter=openrouter,
        )
    finally:
        await bot.session.close()


def _callback_message(callback: CallbackQuery) -> Message | None:
    return callback.message if isinstance(callback.message, Message) else None


def _callback_id(callback: CallbackQuery, prefix: str) -> int:
    data = callback.data or ""
    if not data.startswith(prefix):
        raise ValueError("Unexpected callback data")
    return int(data[len(prefix) :])


async def _remove_callback_keyboard(callback: CallbackQuery) -> None:
    target = _callback_message(callback)
    if target is None:
        return
    try:
        await target.edit_reply_markup(reply_markup=None)
    except TelegramAPIError:
        pass
