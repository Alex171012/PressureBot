from datetime import datetime, timedelta

import pytest

from pressurebot.charts import create_chart
from pressurebot.formatting import measurements_csv
from pressurebot.models import Measurement
from pressurebot.timeutils import UTC, utc_now


def make_measurement(measurement_id: int, hours_ago: int, pulse: int | None) -> Measurement:
    now = utc_now()
    return Measurement(
        id=measurement_id,
        user_id=123,
        systolic=120 + measurement_id,
        diastolic=80 + measurement_id,
        pulse=pulse,
        measured_at=now - timedelta(hours=hours_ago),
        source="manual",
        created_at=now,
    )


def test_chart_is_a_nonempty_png() -> None:
    measurements = [
        make_measurement(1, 20, 70),
        make_measurement(2, 10, None),
        make_measurement(3, 1, 74),
    ]
    chart = create_chart(measurements, "Europe/Moscow", 7)
    assert chart.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(chart) > 1000


def test_chart_requires_measurements() -> None:
    with pytest.raises(ValueError):
        create_chart([], "Europe/Moscow", 7)


def test_csv_contains_local_and_utc_times() -> None:
    measurement = Measurement(
        id=1,
        user_id=123,
        systolic=120,
        diastolic=80,
        pulse=None,
        measured_at=datetime(2026, 1, 1, 5, 0, tzinfo=UTC),
        source="photo",
        created_at=datetime(2026, 1, 1, 5, 1, tzinfo=UTC),
    )
    content = measurements_csv([measurement], "Europe/Moscow").decode("utf-8-sig")
    assert "measured_at_local" in content
    assert "2026-01-01T08:00:00+03:00" in content
    assert "2026-01-01T05:00:00+00:00" in content
    assert "120,80,,photo" in content
