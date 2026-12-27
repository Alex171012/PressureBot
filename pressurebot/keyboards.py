from collections.abc import Sequence

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from pressurebot.models import Reminder


def confirmation_keyboard(pending_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Сохранить", callback_data=f"measure:confirm:{pending_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    text="✏️ Исправить", callback_data=f"measure:edit:{pending_id}"
                ),
                InlineKeyboardButton(
                    text="📷 Другое фото", callback_data=f"measure:retry:{pending_id}"
                ),
            ],
            [InlineKeyboardButton(text="Отменить", callback_data=f"measure:cancel:{pending_id}")],
        ]
    )


def recognition_error_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Ввести вручную", callback_data="measure:manual")],
            [InlineKeyboardButton(text="📷 Отправить другое фото", callback_data="measure:photo")],
        ]
    )


def manual_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Ввести вручную", callback_data="measure:manual")]
        ]
    )


def average_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📊 Взять за 10 минут", callback_data="average:10")]
        ]
    )


def cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Отменить", callback_data="state:cancel")]]
    )


def reminders_keyboard(has_reminders: bool) -> InlineKeyboardMarkup:
    buttons = [[InlineKeyboardButton(text="➕ Добавить время", callback_data="reminders:add")]]
    if has_reminders:
        buttons.append(
            [InlineKeyboardButton(text="🗑 Удалить время", callback_data="reminders:delete")]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def reminder_delete_keyboard(reminders: Sequence[Reminder]) -> InlineKeyboardMarkup:
    buttons = [
        [
            InlineKeyboardButton(
                text=f"🗑 {reminder.local_time}",
                callback_data=f"reminder:delete:{reminder.id}",
            )
        ]
        for reminder in reminders
    ]
    buttons.append([InlineKeyboardButton(text="Отменить", callback_data="state:cancel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def graph_period_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="7 дней", callback_data="graph:7"),
                InlineKeyboardButton(text="30 дней", callback_data="graph:30"),
                InlineKeyboardButton(text="90 дней", callback_data="graph:90"),
            ]
        ]
    )


def measurement_delete_keyboard(measurement_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗑 Удалить запись",
                    callback_data=f"history:delete:{measurement_id}",
                )
            ]
        ]
    )


def measurement_delete_confirmation_keyboard(measurement_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✅ Да, удалить",
                    callback_data=f"history:confirm:{measurement_id}",
                )
            ],
            [
                InlineKeyboardButton(
                    text="Отменить", callback_data=f"history:cancel:{measurement_id}"
                )
            ],
        ]
    )
