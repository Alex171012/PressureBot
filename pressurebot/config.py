from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    telegram_bot_token: SecretStr
    openrouter_api_key: SecretStr
    openrouter_model: str
    allowed_telegram_ids: str

    timezone: str = "Europe/Moscow"
    database_path: Path = Path("data/pressurebot.db")
    log_level: str = "INFO"

    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_timeout_seconds: float = Field(default=90, gt=0)
    openrouter_max_tokens: int = Field(default=1000, ge=100, le=8000)
    app_url: str = "https://github.com/Alex171012/PressureBot"

    max_image_size_bytes: int = Field(default=15 * 1024 * 1024, gt=0)
    max_image_dimension: int = Field(default=1280, ge=512, le=4096)
    pending_ttl_hours: int = Field(default=24, ge=1, le=168)
    max_reminders_per_user: int = Field(default=12, ge=1, le=50)

    @field_validator("openrouter_model")
    @classmethod
    def model_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("OPENROUTER_MODEL must name a vision-capable model")
        return value

    @field_validator("log_level")
    @classmethod
    def normalize_log_level(cls, value: str) -> str:
        value = value.upper()
        if value not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        return value

    @model_validator(mode="after")
    def validate_settings(self) -> "Settings":
        _ = self.allowed_ids
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"Unknown TIMEZONE: {self.timezone}") from exc
        return self

    @property
    def allowed_ids(self) -> frozenset[int]:
        parts = [part.strip() for part in self.allowed_telegram_ids.split(",") if part.strip()]
        if not parts:
            raise ValueError("ALLOWED_TELEGRAM_IDS must contain at least one Telegram user ID")
        try:
            ids = frozenset(int(part) for part in parts)
        except ValueError as exc:
            raise ValueError("ALLOWED_TELEGRAM_IDS must be comma-separated integers") from exc
        if any(user_id <= 0 for user_id in ids):
            raise ValueError("Telegram user IDs must be positive integers")
        return ids
