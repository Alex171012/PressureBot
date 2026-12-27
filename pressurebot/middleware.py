import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import Chat, TelegramObject
from aiogram.types import User as TelegramUser

from pressurebot.db import Database

logger = logging.getLogger(__name__)


class PrivateAllowedUserMiddleware(BaseMiddleware):
    """Allow only private chats belonging to explicitly configured Telegram users."""

    def __init__(self, allowed_ids: frozenset[int], database: Database, timezone: str):
        self.allowed_ids = allowed_ids
        self.database = database
        self.timezone = timezone

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user: TelegramUser | None = data.get("event_from_user")
        chat: Chat | None = data.get("event_chat")
        if user is None or user.id not in self.allowed_ids:
            logger.warning("Blocked update from an unauthorized Telegram user")
            return None
        if chat is not None and chat.type != "private":
            logger.warning("Blocked PressureBot update from a non-private chat")
            return None

        data["db_user"] = await self.database.ensure_user(user.id, self.timezone)
        return await handler(event, data)
