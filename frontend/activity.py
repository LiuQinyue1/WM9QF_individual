"""Calendar controls affect only the overview's activity plot and its data table."""

from calendar import monthrange
from datetime import date, timedelta

from django.core.paginator import Paginator

from backend.domain import BasketRecord
from backend.services.analytics import PERIOD_UNITS, BasketAnalytics
from frontend.charts import VisualisationService

UNITS = PERIOD_UNITS
WINDOWS = ("all", *UNITS)


def window_start(end: date, window: str) -> date:
    """Inclusive start of the trailing window ending on the latest selected date."""
    if window == "all":
        return date.min
    if window in ("day", "week"):
        return date.fromordinal(max(1, end.toordinal() - (6 if window == "week" else 0)))
    # Exclude the matching date one month or year ago. Clamp a missing day
    # (e.g. 31 February) to the last day of the earlier month.
    offset = 1 if window == "month" else 12
    year, month = divmod(end.year * 12 + end.month - 1 - offset, 12)
    if year < 1:
        return date.min
    month += 1
    day = min(end.day, monthrange(year, month)[1])
    return date(year, month, day) + timedelta(days=1)


def _chart_row(row: dict, unit: str) -> dict:
    """Add a readable label and a calendar coordinate to an observed period."""
    day = row["date"]
    if unit == "day":
        return {**row, "ordinal": day.toordinal(), "label": day.isoformat()}
    if unit == "week":
        year, week, _ = day.isocalendar()
        return {**row, "ordinal": (day.toordinal() - 1) // 7, "label": f"{year:04d}-W{week:02d}"}
    if unit == "month":
        return {**row, "ordinal": day.year * 12 + day.month, "label": day.isoformat()[:7]}
    return {**row, "ordinal": day.year, "label": f"{day.year:04d}"}


def activity_data(
    records: list[BasketRecord],
    analysis: dict,
    dashboard: dict,
    unit: str,
    window: str,
    page: str | None,
) -> dict:
    """Use the existing snapshot. Never change the analysis or the export filters."""
    end = dashboard["end"]
    start = max(dashboard["start"], window_start(end, window)) if end else None
    if unit == "month" and window == "all":
        rows = [{**r, "label": r["month"], "date": date.fromisoformat(r["month"] + "-01")}
                for r in dashboard["monthly"]]
    else:
        periods = BasketAnalytics.period_activity(
            records, analysis["daily_activity"], unit, start=start, end=end,
        )
        rows = [_chart_row(row, unit) for row in periods]
    return {
        "unit": unit, "window": window, "units": UNITS, "start": start, "end": end,
        "rows": rows, "page": Paginator(rows, 100).get_page(page),
        "expanded": page is not None, "monthly": unit == "month" and window == "all",
        "svg": VisualisationService().activity_svg(rows, unit),
    }
