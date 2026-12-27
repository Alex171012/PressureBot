import pytest
from pydantic import ValidationError

from pressurebot.config import Settings


def make_settings(**overrides) -> Settings:
    values = {
        "_env_file": None,
        "telegram_bot_token": "telegram",
        "openrouter_api_key": "key",
        "openrouter_model": "test/vision",
        "allowed_telegram_ids": "123, 456,123",
    }
    values.update(overrides)
    return Settings(**values)


def test_allowed_ids_are_parsed_and_deduplicated() -> None:
    settings = make_settings()
    assert settings.allowed_ids == frozenset({123, 456})
    assert settings.timezone == "Europe/Moscow"
    assert settings.openrouter_max_tokens == 1000


def test_openrouter_max_tokens_is_configurable() -> None:
    assert make_settings(openrouter_max_tokens=2000).openrouter_max_tokens == 2000


@pytest.mark.parametrize(
    "overrides",
    [
        {"allowed_telegram_ids": ""},
        {"allowed_telegram_ids": "abc"},
        {"allowed_telegram_ids": "-1"},
        {"openrouter_model": " "},
        {"timezone": "Not/A-Timezone"},
    ],
)
def test_invalid_settings_are_rejected(overrides) -> None:
    with pytest.raises(ValidationError):
        make_settings(**overrides)
