from pathlib import Path

import pytest
import pytest_asyncio

from pressurebot.config import Settings
from pressurebot.db import Database


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        telegram_bot_token="telegram-test-token",
        openrouter_api_key="openrouter-test-key",
        openrouter_model="test/vision-model",
        allowed_telegram_ids="123,456",
        database_path=tmp_path / "pressurebot-test.db",
    )


@pytest_asyncio.fixture
async def database(settings: Settings) -> Database:
    database = Database(settings.database_path)
    await database.initialize()
    return database
