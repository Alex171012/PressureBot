from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Reading:
    systolic: int
    diastolic: int
    pulse: int | None

    def __post_init__(self) -> None:
        validate_reading(self.systolic, self.diastolic, self.pulse)


@dataclass(frozen=True, slots=True)
class User:
    telegram_id: int
    timezone: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Reminder:
    id: int
    user_id: int
    local_time: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Measurement:
    id: int
    user_id: int
    systolic: int
    diastolic: int
    pulse: int | None
    measured_at: datetime
    source: str
    created_at: datetime
    is_average: bool = False
    sample_count: int = 1
    window_started_at: datetime | None = None
    window_ended_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PendingMeasurement:
    id: int
    user_id: int
    systolic: int
    diastolic: int
    pulse: int | None
    measured_at: datetime
    source: str
    created_at: datetime
    expires_at: datetime


def validate_reading(systolic: int, diastolic: int, pulse: int | None) -> None:
    """Reject impossible/typo-like values, without interpreting medical state."""

    values = (("systolic", systolic), ("diastolic", diastolic), ("pulse", pulse))
    for name, value in values:
        if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
            raise ValueError(f"{name} must be an integer or null")

    if not 50 <= systolic <= 300:
        raise ValueError("Верхнее давление должно быть в диапазоне 50–300")
    if not 20 <= diastolic <= 200:
        raise ValueError("Нижнее давление должно быть в диапазоне 20–200")
    if systolic <= diastolic:
        raise ValueError("Верхнее давление должно быть больше нижнего")
    if pulse is not None and not 20 <= pulse <= 260:
        raise ValueError("Пульс должен быть в диапазоне 20–260 или отсутствовать")
