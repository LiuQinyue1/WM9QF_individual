"""Dependency-free, accessible SVG charts built from prepared analysis results.

All variable text is escaped as XML text. Charts do not load external resources,
execute JavaScript, or re-query/clean records. Every histogram observation is
retained, including when integer-aligned bins are combined for readability.
"""

from collections import Counter
from collections.abc import Callable
from datetime import date, datetime
from html import escape
from math import ceil, isfinite, log10
from unicodedata import east_asian_width

from backend.exceptions import ValidationError


def _xml_text(value: object) -> str:
    """Escape text and exclude code points forbidden in XML 1.0."""
    text = str(value)
    allowed = (
        character
        for character in text
        if character in "\t\n\r"
        or 0x20 <= ord(character) <= 0xD7FF
        or 0xE000 <= ord(character) <= 0xFFFD
        or 0x10000 <= ord(character) <= 0x10FFFF
    )
    return escape("".join(allowed), quote=True)


def _count(value: object) -> int:
    """Accept non-negative integer chart counts, not HTML-like values."""
    if isinstance(value, bool):
        raise ValidationError("Chart counts must be non-negative integers.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValidationError("Chart counts must be non-negative integers.") from exc
    if not isfinite(number) or number < 0 or not number.is_integer():
        raise ValidationError("Chart counts must be non-negative integers.")
    return int(number)


def histogram_rows(basket_sizes: list[dict]) -> list[dict]:
    """Use identical integer-aligned bins in the histogram and its text alternative."""
    sizes = [_count(row["distinct_items"]) for row in basket_sizes]
    if not sizes:
        return []
    low, high = min(sizes), max(sizes)
    width = max(1, ceil((high - low + 1) / 25))
    counts = Counter((size - low) // width for size in sizes)
    rows = []
    for index, start in enumerate(range(low, high + 1, width)):
        stop = min(high, start + width - 1)
        label = str(start) if start == stop else f"{start}–{stop}"
        rows.append({"label": label, "count": counts[index]})
    return rows


def _count_scale(low: int, high: int) -> tuple[int, int, int]:
    """Choose evenly spaced integer ticks with room for the largest observation."""
    # A flat series needs context. A histogram always passes zero as its low value.
    if high == low:
        low = 0
    target = max(1, (high - low) / 5)
    unit = 10 ** int(log10(target))
    step = next(ceil(unit * factor) for factor in (1, 2, 2.5, 5, 10) if unit * factor >= target)
    minimum = low // step * step
    maximum = max(minimum + step, ceil(high / step) * step)
    return minimum, maximum, step


def _short_label(value: str, available: float, size: int) -> str:
    """Keep long product codes out of the bars. The table retains the full name."""
    width = 0.0
    for index, char in enumerate(value):
        if east_asian_width(char) in ("W", "F") or char in "MWmw@%&#":
            width += 1.05
        elif char in "ijlItf.,:;|!' /":
            width += 0.36
        elif char.isupper():
            width += 0.8
        else:
            width += 0.57
        if width * size > available - size * 0.9:
            return value[:index].rstrip() + "…"
    return value


class VisualisationService:
    """Render reproducible SVGs, expanding the viewport for longer rankings."""

    WIDTH = 800
    HEIGHT = 420
    BLUE = "#3756db"
    TEAL = "#08796e"
    INDIGO = "#5844bd"
    INK = "#17233d"
    MUTED = "#485973"
    GRID = "#d7deeb"
    MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()

    def render(self, kind: str, analysis: dict) -> bytes:
        """Render one of the five charts without modifying the analysis."""
        renderers = {
            "items": self._items,
            "members": self._members,
            "trend": self._trend,
            "sizes": self._sizes,
            "ecdf": self._ecdf,
        }
        if kind not in renderers:
            raise ValidationError("Unknown chart. Choose items, members, trend, sizes, or ecdf.")
        return renderers[kind](analysis).encode("utf-8")

    def _frame(
        self,
        title: str,
        description: str,
        body: str,
        *,
        height: int = HEIGHT,
        prefix: str = "chart",
    ) -> str:
        # The embedding figure supplies a visible heading and an equivalent data table.
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="{height}" '
            f'viewBox="0 0 800 {height}" role="img" aria-labelledby="{prefix}-title" '
            f'aria-describedby="{prefix}-description" font-family="Segoe UI, Arial, sans-serif">'
            f'<title id="{prefix}-title">{_xml_text(title)}</title>'
            f'<desc id="{prefix}-description">{_xml_text(description)}</desc>'
            f'<rect width="800" height="{height}" fill="#ffffff"/>'
            f'{body}</svg>'
        )

    def _text(
        self,
        x: float,
        y: float,
        value: object,
        *,
        size: int = 22,
        anchor: str = "start",
        fill: str = INK,
        weight: str = "500",
    ) -> str:
        return (
            f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}" fill="{fill}">{_xml_text(value)}</text>'
        )

    def _grid_line(self, left: float, right: float, y: float, label: str, base: bool) -> str:
        dash = "" if base else ' stroke-dasharray="5 6"'
        return (
            f'<path d="M{left:.2f},{y:.2f}H{right:.2f}" stroke="{self.GRID}" '
            f'stroke-width="1.6"{dash}/>'
            + self._text(left - 16, y + 7, label, anchor="end", fill=self.MUTED)
        )

    def _empty(self, title: str, description: str, *, prefix: str = "chart") -> str:
        body = self._text(400, 220, "No data for the selected filters.", anchor="middle", size=24)
        return self._frame(title, description, body, prefix=prefix)

    def _count_axes(
        self, scale: tuple, left: float, top: float, right: float, bottom: float
    ) -> str:
        low, high, step = scale
        content = []
        for tick in range(low, high + 1, step):
            y = bottom - (tick - low) / (high - low) * (bottom - top)
            content.append(self._grid_line(left, right, y, f"{tick:,}", tick == low))
        return "".join(content)

    def _items(self, analysis: dict) -> str:
        return self._ranked_bars(
            analysis.get("item_frequency", []), "item", "Most frequent items",
            "Top 10 by basket appearances. Repeated rows in one basket count once.",
        )

    def _members(self, analysis: dict) -> str:
        return self._ranked_bars(
            analysis.get("member_activity", []), "member", "Most active members",
            "Top 20 by baskets, then item records, then member number. "
            "A basket is one shopping day.",
            limit=20,
        )

    def _ranked_bars(
        self, data: list[dict], label_key: str, title: str, description: str, *, limit: int = 10
    ) -> str:
        """Match the table's secondary and final ordering when counts tie."""
        rows = sorted(
            data,
            key=lambda row: (
                -_count(row["baskets"]),
                -_count(row.get("records", 0)),
                str(row[label_key]),
            ),
        )[:limit]
        if not rows:
            return self._empty(title, description)
        counts = [_count(row["baskets"]) for row in rows]
        upper = max(1, max(counts))
        left = 249 if label_key == "item" else 172
        right = 790 - max(78, len(f"{upper:,}") * 14 + 12)
        colour = self.TEAL if label_key == "item" else self.INDIGO
        height = max(self.HEIGHT, 20 + 40 * len(rows))
        content = [
            f'<defs><clipPath id="names"><rect width="{left - 12}" '
            f'height="{height}"/></clipPath></defs>'
        ]
        labels = []
        for index, (row, count) in enumerate(zip(rows, counts, strict=True)):
            y = 30 + index * 40
            item = str(row[label_key])
            label = _short_label(item, left - 24, 23)
            labels.append(f"{item} ({count:,})")
            content.append(
                '<g clip-path="url(#names)">' + self._text(5, y + 8, label, size=23) + "</g>"
            )
            content.append(
                f'<rect x="{left}" y="{y - 10}" width="{right - left}" height="20" '
                'rx="6" fill="#eff3f8"/>'
                f'<rect x="{left}" y="{y - 10}" width="{count / upper * (right - left):.2f}" '
                f'height="20" rx="6" fill="{colour}">'
                f'<title>{_xml_text(item)}: {count:,} baskets</title></rect>'
            )
            content.append(
                self._text(794, y + 8, f"{count:,}", anchor="end", size=23, weight="600")
            )
        return self._frame(
            title, description + " " + ", ".join(labels) + ".", "".join(content), height=height,
        )

    def _trend(self, analysis: dict) -> str:
        """Adapt the original monthly API to the common activity renderer."""
        periods = []
        for row in analysis.get("monthly_activity", []):
            month = str(row["month"])
            try:
                first = datetime.strptime(month, "%Y-%m").date()
            except ValueError as exc:
                raise ValidationError("Monthly chart requires YYYY-MM dates.") from exc
            periods.append({
                "date": first,
                "ordinal": first.year * 12 + first.month,
                "label": month,
                "baskets": row["baskets"],
            })
        return self.activity_svg(periods, "month")

    @staticmethod
    def _visible_indices(points: list[tuple], span: int) -> list[int]:
        """Bound the path while keeping observed peaks, troughs and calendar spacing.

        For dense series, reserve roughly four SVG units per interval. Emit the
        original minimum and maximum in chronological order for each interval.
        Never average counts or add observations for missing periods.
        """
        if len(points) <= 320 or not span:
            return list(range(len(points)))
        first = points[0][0]
        extremes = {}
        for i, (stamp, count, _, _) in enumerate(points):
            column = (stamp - first) * 160 // span
            lo, hi = extremes.get(column, (i, i))
            extremes[column] = (
                i if count < points[lo][1] else lo,
                i if count > points[hi][1] else hi,
            )
        indices = {0, len(points) - 1}
        for lo, hi in extremes.values():
            indices.update((lo, hi))
        return sorted(indices)

    @staticmethod
    def _activity_points(rows: list[dict]) -> list[tuple[int, int, date, str]]:
        """Validate and order the observed periods without mutating the source rows."""
        points = []
        for row in rows:
            stamp, start = row["ordinal"], row["date"]
            if type(stamp) is not int or not isinstance(start, date):
                raise ValidationError(
                    "Activity periods require a calendar date and integer ordinal."
                )
            points.append((stamp, _count(row["baskets"]), start, str(row["label"])))
        points.sort(key=lambda point: point[0])
        return points

    def _activity_line(
        self,
        coordinates: list[tuple[float, float]],
        point_count: int,
        *,
        prefix: str,
        left: float,
        bottom: float,
    ) -> str:
        """Join visible extrema and fill the area between the line and the baseline."""
        path = " ".join(
            f'{"M" if j == 0 else "L"}{x:.2f},{y:.2f}'
            for j, (x, y) in enumerate(coordinates)
        )
        width = 5 if point_count <= 40 else 3 if point_count <= 120 else 2
        return (
            f'<defs><linearGradient id="{prefix}-wash" x1="0" y1="0" x2="0" y2="1">'
            f'<stop offset="0" stop-color="{self.BLUE}" stop-opacity=".21"/>'
            f'<stop offset="1" stop-color="{self.BLUE}" stop-opacity=".015"/>'
            '</linearGradient></defs>'
            f'<path d="{path} V{bottom} H{left} Z" fill="url(#{prefix}-wash)"/>'
            f'<path d="{path}" fill="none" stroke="{self.BLUE}" stroke-width="{width}" '
            'stroke-linejoin="round" stroke-linecap="round"/>'
        )

    def _activity_markers(
        self, points: list[tuple], indices: list[int], coordinates: list[tuple[float, float]]
    ) -> str:
        """Show endpoints on dense plots and individually labelled points on short series."""
        markers = []
        for i, (x, y) in zip(indices, coordinates, strict=True):
            endpoint = i in (0, len(points) - 1)
            if not endpoint and len(points) > 40:
                continue
            _, count, _, label = points[i]
            radius = 7 if endpoint else 5
            fill = self.BLUE if endpoint else "#ffffff"
            border = "#ffffff" if endpoint else self.BLUE
            markers.append(
                f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}" fill="{fill}" '
                f'stroke="{border}" stroke-width="3">'
                f'<title>{_xml_text(label)}: {count:,} baskets</title></circle>'
            )
        return "".join(markers)

    def _period_label(self, start: date, unit: str, centuries: bool) -> str:
        if unit == "week":
            iso = start.isocalendar()
            return f"{iso.year:04d}-W{iso.week:02d}"
        if unit == "year":
            return f"{start.year:04d}"
        month = self.MONTHS[start.month - 1]
        year = f"{start.year:04d}" if centuries else f"’{start.year % 100:02d}"
        if unit == "day":
            return f"{start.day} {month} {year}"
        return f"{month} {year}"

    def _activity_ticks(
        self,
        points: list[tuple],
        unit: str,
        x_position: Callable[[int], float],
        right: float,
        centuries: bool,
    ) -> str:
        """Use real calendar dates for axis ticks independently of line simplification."""
        content = []
        gap = {"day": 142, "week": 126, "month": 103, "year": 90}[unit]
        if centuries:
            gap = max(gap, 150)
        last_label = -1000.0
        for i, (stamp, _, start, _) in enumerate(points):
            x = x_position(stamp)
            endpoint = i in (0, len(points) - 1)
            if not endpoint and (x - last_label < gap or right - x < gap * .84):
                continue
            label = self._period_label(start, unit, centuries)
            content.append(self._text(x, 398, label, anchor="middle", fill=self.MUTED))
            last_label = x
        return "".join(content)

    def activity_svg(self, rows: list[dict], unit: str) -> str:
        """Plot observed calendar periods. Exact values stay available in the source table."""
        periods = {"day": "Daily", "week": "Weekly", "month": "Monthly", "year": "Yearly"}
        if unit not in periods:
            raise ValidationError("Choose day, week, month or year for basket activity.")
        title = f"{periods[unit]} basket activity"
        prefix = f"activity-{unit}-plot"
        description = f"Baskets per observed {unit}. Horizontal spacing reflects calendar time."
        if not rows:
            return self._empty(title, description, prefix=prefix)

        points = self._activity_points(rows)
        lowest, highest = min(p[1] for p in points), max(p[1] for p in points)
        low, high, step = _count_scale(lowest, highest)
        span = points[-1][0] - points[0][0]
        centuries = points[-1][2].year - points[0][2].year >= 100
        margin = 76 if unit in ("day", "week") or centuries else 43
        left, right = (110 if high > 9999 else 82), 800 - margin
        top, bottom = 30, 354
        content = [self._count_axes((low, high, step), left, top, right, bottom)]

        def x_position(stamp: int) -> float:
            if not span:
                return (left + right) / 2
            return left + (stamp - points[0][0]) / span * (right - left)

        indices = self._visible_indices(points, span)
        coordinates = [
            (
                x_position(points[i][0]),
                bottom - (points[i][1] - low) / (high - low) * (bottom - top),
            )
            for i in indices
        ]
        if span:
            content.append(self._activity_line(
                coordinates, len(points), prefix=prefix, left=left, bottom=bottom,
            ))
        content.append(self._activity_markers(points, indices, coordinates))
        content.append(self._activity_ticks(points, unit, x_position, right, centuries))
        description += (
            f" The vertical axis runs from {low:,} to {high:,} baskets."
            f" {points[0][3]} to {points[-1][3]}."
            f" Observed counts range from {lowest:,} to {highest:,}."
        )
        if len(indices) < len(points):
            description += (
                f" The plot shows local highs and lows across {len(points):,} observed periods."
            )
        return self._frame(title, description, "".join(content), prefix=prefix)

    def _sizes(self, analysis: dict) -> str:
        title = "Basket size distribution"
        sizes = analysis.get("basket_sizes", [])
        bins = histogram_rows(sizes)
        description = "Size counts distinct item types per basket."
        if not bins:
            return self._empty(title, description)
        peak = max(row["count"] for row in bins)
        low, high, step = _count_scale(0, peak)
        left, right, top, bottom = 110, 770, 38, 312
        content = [self._count_axes((low, high, step), left, top, right, bottom)]
        slot = (right - left) / len(bins)
        last_edge = 0
        for index, row in enumerate(bins):
            label, count = row["label"], row["count"]
            height = count / high * (bottom - top)
            x = left + index * slot
            content.append(
                f'<rect x="{x + slot * 0.10:.2f}" y="{bottom - height:.2f}" '
                f'width="{slot * 0.80:.2f}" height="{height:.2f}" rx="3" fill="{self.INDIGO}">'
                f'<title>{label} distinct items: {count:,} baskets</title></rect>'
            )
            half_width = 7 * len(label)
            centre = x + slot / 2
            if centre - half_width >= last_edge + 16 and centre + half_width < 799:
                content.append(self._text(centre, 348, label, anchor="middle", fill=self.MUTED))
                last_edge = centre + half_width
            if slot >= max(42, 11 * len(f"{peak:,}")) or (count == peak and len(bins) <= 10):
                content.append(
                    self._text(x + slot / 2, bottom - height - 10, f"{count:,}", anchor="middle",
                               size=20, weight="600")
                )
        content.append(
            self._text((left + right) / 2, 401, "Distinct items per basket", anchor="middle")
        )
        if "–" in bins[0]["label"]:
            description += f" All {len(sizes):,} baskets retained in integer-aligned bins."
        description += f" Baskets (n = {len(sizes):,}). "
        description += ", ".join(f'{b["label"]} items ({b["count"]:,})' for b in bins) + "."
        return self._frame(title, description, "".join(content))

    def _ecdf(self, analysis: dict) -> str:
        title = "Cumulative basket size"
        description = (
            "Observed proportion of baskets with at most the stated number of distinct item types."
        )
        rows = analysis.get("ecdf", [])
        if not rows:
            return self._empty(title, description)
        points = []
        for row in rows:
            size = _count(row["size"])
            try:
                proportion = float(row["proportion"])
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValidationError("ECDF proportions must lie between zero and one.") from exc
            if not isfinite(proportion) or not 0 <= proportion <= 1:
                raise ValidationError("ECDF proportions must lie between zero and one.")
            points.append((size, proportion))
        points.sort()
        if any(points[index][1] > points[index + 1][1] for index in range(len(points) - 1)):
            raise ValidationError("ECDF proportions must be non-decreasing.")
        left, right, top, bottom = 90, 754, 38, 312
        maximum = max(1, points[-1][0] + 1)
        content = []
        for quarter in range(5):
            y = bottom - quarter / 4 * (bottom - top)
            content.append(self._grid_line(left, right, y, f"{quarter * 25}%", quarter == 0))
        path = [f"M{left:.2f},{bottom:.2f}"]
        marks = []
        for size, proportion in points:
            x = left + size / maximum * (right - left)
            y = bottom - proportion * (bottom - top)
            path.extend((f"H{x:.2f}", f"V{y:.2f}"))
            if len(points) <= 32:
                marks.append(
                    f'<circle cx="{x:.2f}" cy="{y:.2f}" r="6" fill="{self.TEAL}" '
                    f'stroke="#ffffff" stroke-width="2">'
                    f"<title>{size}: {proportion:.2%}</title></circle>"
                )
        path.append(f"H{right:.2f}")
        content.append(
            f'<path d="{" ".join(path)}" fill="none" stroke="{self.TEAL}" '
            'stroke-linejoin="round" stroke-width="5"/>'
        )
        content.extend(marks)
        tick_step = max(1, ceil(maximum / (5 if maximum > 9999 else 8)))
        for tick in range(0, maximum + 1, tick_step):
            x = left + tick / maximum * (right - left)
            content.append(self._text(x, 348, f"{tick:,}", anchor="middle", fill=self.MUTED))
        content.append(
            self._text((left + right) / 2, 401, "Distinct items per basket", anchor="middle")
        )
        description += " " + ", ".join(f"{size} ({p:.2%})" for size, p in points[:25]) + "."
        return self._frame(title, description, "".join(content))

