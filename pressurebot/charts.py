from collections.abc import Sequence
from io import BytesIO
from zoneinfo import ZoneInfo

import matplotlib

matplotlib.use("Agg")

import matplotlib.dates as mdates
import matplotlib.pyplot as plt

from pressurebot.models import Measurement
from pressurebot.timeutils import to_local


def create_chart(measurements: Sequence[Measurement], timezone_name: str, days: int) -> bytes:
    if not measurements:
        raise ValueError("At least one measurement is required")

    timezone = ZoneInfo(timezone_name)
    dates = [to_local(item.measured_at, timezone_name) for item in measurements]
    has_pulse = any(item.pulse is not None for item in measurements)

    figure, axes = plt.subplots(
        2 if has_pulse else 1,
        1,
        figsize=(10, 7 if has_pulse else 5.5),
        dpi=150,
        squeeze=False,
    )
    pressure_axis = axes[0][0]
    try:
        pressure_axis.plot(
            dates,
            [item.systolic for item in measurements],
            marker="o",
            markersize=5,
            linewidth=1.8,
            color="#d1495b",
            label="Верхнее",
        )
        pressure_axis.plot(
            dates,
            [item.diastolic for item in measurements],
            marker="o",
            markersize=5,
            linewidth=1.8,
            color="#00798c",
            label="Нижнее",
        )
        pressure_axis.set_title(f"Артериальное давление за {days} дн.", fontsize=15)
        pressure_axis.set_ylabel("мм рт. ст.")
        pressure_axis.grid(True, alpha=0.25)
        pressure_axis.legend(loc="best")
        _set_pressure_limits(
            pressure_axis,
            [item.systolic for item in measurements] + [item.diastolic for item in measurements],
        )

        bottom_axis = pressure_axis
        if has_pulse:
            bottom_axis = axes[1][0]
            pulse_points = [
                (date, item.pulse)
                for date, item in zip(dates, measurements, strict=True)
                if item.pulse is not None
            ]
            bottom_axis.plot(
                [point[0] for point in pulse_points],
                [point[1] for point in pulse_points],
                marker="o",
                markersize=5,
                linewidth=1.8,
                color="#2e7d32",
            )
            bottom_axis.set_title("Пульс", fontsize=13)
            bottom_axis.set_ylabel("уд/мин")
            bottom_axis.grid(True, alpha=0.25)
            _set_pressure_limits(bottom_axis, [int(point[1]) for point in pulse_points])

        locator = mdates.AutoDateLocator(minticks=4, maxticks=8)
        bottom_axis.xaxis.set_major_locator(locator)
        date_format = "%d.%m.%Y\n%H:%M" if days <= 7 else "%d.%m.%Y"
        bottom_axis.xaxis.set_major_formatter(mdates.DateFormatter(date_format, tz=timezone))
        bottom_axis.set_xlabel("Дата и время" if days <= 7 else "Дата")

        figure.tight_layout()
        output = BytesIO()
        figure.savefig(output, format="png", bbox_inches="tight")
        return output.getvalue()
    finally:
        plt.close(figure)


def _set_pressure_limits(axis, values: list[int]) -> None:
    low = min(values)
    high = max(values)
    margin = max(5, int((high - low) * 0.15))
    axis.set_ylim(low - margin, high + margin)
