import re

from pressurebot.models import Reading

_READING_SLASH_RE = re.compile(r"(\d{2,3})\s*/\s*(\d{2,3})(?:\s+(\d{2,3}))?")
_READING_SPACES_RE = re.compile(r"(\d{2,3})\s+(\d{2,3})(?:\s+(\d{2,3}))?")
_TIME_RE = re.compile(r"(\d{1,2}):(\d{2})")


def parse_reading_text(text: str) -> Reading:
    """Parse formats such as '120/80 72', '120/80' or '120 80 72'."""

    normalized = text.strip().replace(",", " ").replace(";", " ")
    match = _READING_SLASH_RE.fullmatch(normalized) or _READING_SPACES_RE.fullmatch(normalized)
    if match is None:
        raise ValueError("Используйте формат: 120/80 72 или 120/80 (пульс необязателен)")

    systolic, diastolic, pulse = match.groups()
    return Reading(
        systolic=int(systolic),
        diastolic=int(diastolic),
        pulse=int(pulse) if pulse is not None else None,
    )


def parse_reminder_times(text: str) -> list[str]:
    """Parse one or more comma/space-separated local times into HH:MM values."""

    parts = [part for part in re.split(r"[\s,;]+", text.strip()) if part]
    if not parts:
        raise ValueError("Введите время, например: 08:00, 14:30, 20:00")

    result: list[str] = []
    for part in parts:
        match = _TIME_RE.fullmatch(part)
        if match is None:
            raise ValueError(f"Некорректное время: {part}. Используйте формат ЧЧ:ММ")
        hour, minute = (int(value) for value in match.groups())
        if hour > 23 or minute > 59:
            raise ValueError(f"Некорректное время: {part}. Используйте формат ЧЧ:ММ")
        normalized = f"{hour:02d}:{minute:02d}"
        if normalized not in result:
            result.append(normalized)
    return result
