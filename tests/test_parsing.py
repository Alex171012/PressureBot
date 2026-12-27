import pytest

from pressurebot.models import Reading
from pressurebot.parsing import parse_reading_text, parse_reminder_times


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("120/80 72", Reading(120, 80, 72)),
        ("120/80", Reading(120, 80, None)),
        ("120 80 72", Reading(120, 80, 72)),
        (" 125 / 85, 68 ", Reading(125, 85, 68)),
        ("125;85;68", Reading(125, 85, 68)),
    ],
)
def test_parse_reading_text(text: str, expected: Reading) -> None:
    assert parse_reading_text(text) == expected


@pytest.mark.parametrize(
    "text",
    ["", "120", "120/80/70", "80/120", "abc", "20/10", "120/80 500"],
)
def test_parse_reading_rejects_invalid_values(text: str) -> None:
    with pytest.raises(ValueError):
        parse_reading_text(text)


def test_parse_reminder_times_normalizes_and_deduplicates() -> None:
    assert parse_reminder_times("8:00, 14:30 20:05 08:00") == [
        "08:00",
        "14:30",
        "20:05",
    ]


@pytest.mark.parametrize("text", ["", "24:00", "12:60", "08-00", "утром"])
def test_parse_reminder_times_rejects_invalid_values(text: str) -> None:
    with pytest.raises(ValueError):
        parse_reminder_times(text)
