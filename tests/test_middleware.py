from typing import cast

from aiogram.types import Chat, TelegramObject
from aiogram.types import User as TelegramUser

from pressurebot.db import Database
from pressurebot.middleware import PrivateAllowedUserMiddleware


async def test_middleware_allows_private_authorized_user(database: Database) -> None:
    middleware = PrivateAllowedUserMiddleware(frozenset({123}), database, "Europe/Moscow")
    data = {
        "event_from_user": TelegramUser(id=123, is_bot=False, first_name="Test"),
        "event_chat": Chat(id=123, type="private"),
    }

    async def handler(event, data):
        return data["db_user"]

    user = await middleware(handler, cast(TelegramObject, object()), data)
    assert user.telegram_id == 123
    assert await database.get_user(123) is not None


async def test_middleware_blocks_unauthorized_user_and_group(database: Database) -> None:
    middleware = PrivateAllowedUserMiddleware(frozenset({123}), database, "Europe/Moscow")
    called = False

    async def handler(event, data):
        nonlocal called
        called = True

    unauthorized = {
        "event_from_user": TelegramUser(id=999, is_bot=False, first_name="Test"),
        "event_chat": Chat(id=999, type="private"),
    }
    await middleware(handler, cast(TelegramObject, object()), unauthorized)
    assert not called
    assert await database.get_user(999) is None

    group = {
        "event_from_user": TelegramUser(id=123, is_bot=False, first_name="Test"),
        "event_chat": Chat(id=-100, type="supergroup"),
    }
    await middleware(handler, cast(TelegramObject, object()), group)
    assert not called
