import csv
from collections.abc import Sequence
from io import StringIO

from pressurebot.models import Measurement, PendingMeasurement
from pressurebot.timeutils import to_local


def format_reading(
    reading: Measurement | PendingMeasurement,
    timezone_name: str,
) -> str:
    local_time = to_local(reading.measured_at, timezone_name)
    pulse = reading.pulse if reading.pulse is not None else "не указан"
    if isinstance(reading, Measurement) and reading.is_average:
        source_line = f"\nИсточник: среднее за 10 минут; исходных измерений: {reading.sample_count}"
    else:
        source_text = {"photo": "Фото", "manual": "Ручной ввод"}.get(reading.source, "")
        source_line = f"\nИсточник: {source_text}" if source_text else ""
    return (
        f"Верхнее: {reading.systolic}\n"
        f"Нижнее: {reading.diastolic}\n"
        f"Пульс: {pulse}\n"
        f"Время: {local_time:%d.%m.%Y %H:%M}{source_line}"
    )


def measurements_csv(measurements: Sequence[Measurement], timezone_name: str) -> bytes:
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\r\n")
    writer.writerow(
        [
            "measured_at_local",
            "measured_at_utc",
            "systolic",
            "diastolic",
            "pulse",
            "source",
            "is_average",
            "sample_count",
            "window_started_at",
            "window_ended_at",
        ]
    )
    for item in measurements:
        writer.writerow(
            [
                to_local(item.measured_at, timezone_name).isoformat(),
                item.measured_at.isoformat(),
                item.systolic,
                item.diastolic,
                item.pulse if item.pulse is not None else "",
                item.source,
                int(item.is_average),
                item.sample_count,
                item.window_started_at.isoformat() if item.window_started_at else "",
                item.window_ended_at.isoformat() if item.window_ended_at else "",
            ]
        )
    return output.getvalue().encode("utf-8-sig")
