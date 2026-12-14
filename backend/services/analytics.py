"""Descriptive basket statistics with explicit record and basket units."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from statistics import mean, median, stdev

from backend.domain import BasketRecord
from backend.exceptions import ValidationError

PERIOD_UNITS = ("day", "week", "month", "year")


def _period_start(day: date, unit: str) -> date:
    """Anchor ISO weeks on Monday, including weeks crossing a calendar year."""
    if unit == "week":
        return day - timedelta(days=day.weekday())
    if unit == "month":
        return day.replace(day=1)
    if unit == "year":
        return day.replace(month=1, day=1)
    return day


class BasketAnalytics:
    """Analyse complete baskets selected by the application's shared filters.

    A basket is one member on one calendar date. Repeated observations remain
    records, but count only once per item in basket-frequency calculations.
    These counts do not establish real unit quantities or separate same-day
    checkout visits.
    """

    @staticmethod
    def group_baskets(
        records: list[BasketRecord],
    ) -> dict[tuple[str, date], list[BasketRecord]]:
        """Group records without sorting or mutating the caller's sequence."""
        baskets: dict[tuple[str, date], list[BasketRecord]] = defaultdict(list)
        for record in records:
            baskets[(record.member_number, record.transaction_date)].append(record)
        return dict(baskets)

    @staticmethod
    def period_activity(
        records: list[BasketRecord],
        daily_activity: list[dict],
        unit: str,
        *,
        start: date | None = None,
        end: date | None = None,
    ) -> list[dict]:
        """Count observed periods in an inclusive window of the same selection.

        Daily basket counts are additive because each basket belongs to one
        day. Members and items can recur across days, so deduplicate them
        within each period after clipping the window.
        """
        if unit not in PERIOD_UNITS:
            raise ValidationError("Choose day, week, month or year for basket activity.")
        by_day: dict[date, date] = {}
        baskets: Counter[date] = Counter()
        for row in daily_activity:
            day = date.fromisoformat(row["date"])
            if (start and day < start) or (end and day > end):
                continue
            stamp = _period_start(day, unit)
            by_day[day] = stamp
            baskets[stamp] += row["baskets"]

        counts: Counter[date] = Counter()
        members: dict[date, set[str]] = defaultdict(set)
        items: dict[date, set[str]] = defaultdict(set)
        for record in records:
            stamp = by_day.get(record.transaction_date)
            if stamp is not None:
                counts[stamp] += 1
                members[stamp].add(record.member_number)
                items[stamp].add(record.item_description)
        return [
            {
                "date": stamp,
                "baskets": baskets[stamp],
                "records": counts[stamp],
                "members": len(members[stamp]),
                "items": len(items[stamp]),
            }
            for stamp in sorted(baskets)
        ]

    @staticmethod
    def _quantile(values: list[int], probability: float) -> float | None:
        """Use linear interpolation between ordered values (type-7 quantile)."""
        if not values:
            return None
        position = (len(values) - 1) * probability
        lower = int(position)
        upper = min(lower + 1, len(values) - 1)
        return values[lower] + (values[upper] - values[lower]) * (position - lower)

    def analyse(self, records: list[BasketRecord]) -> dict:
        """Return deterministic, presentation-independent descriptive results.

        Item ranks use basket appearances first and retained record counts
        second. Sample standard deviation is undefined for fewer than two
        baskets, so its value is None in that case. Empty-set averages and
        quantiles are also None rather than misleading zero measurements.
        """
        baskets = self.group_baskets(records)
        record_frequency = Counter(record.item_description for record in records)
        basket_frequency: Counter[str] = Counter()
        member_records = Counter(record.member_number for record in records)
        member_baskets: Counter[str] = Counter()
        daily_baskets: Counter[str] = Counter()
        purchase_dates: dict[tuple[str, str], set[date]] = defaultdict(set)
        basket_sizes = []

        for (member, transaction_date), basket_records in sorted(baskets.items()):
            distinct_items = {record.item_description for record in basket_records}
            basket_frequency.update(distinct_items)
            member_baskets[member] += 1
            day = transaction_date.isoformat()
            daily_baskets[day] += 1
            basket_sizes.append(
                {
                    "member": member,
                    "date": day,
                    "records": len(basket_records),
                    "distinct_items": len(distinct_items),
                }
            )
            for item in distinct_items:
                purchase_dates[(member, item)].add(transaction_date)

        daily = [
            {"date": day, "baskets": count} for day, count in sorted(daily_baskets.items())
        ]
        monthly = [
            {
                "month": row["date"].isoformat()[:7],
                "baskets": row["baskets"],
                "records": row["records"],
                "members": row["members"],
                "items": row["items"],
            }
            for row in self.period_activity(records, daily, "month")
        ]
        item_frequency = [
            {"item": item, "records": record_frequency[item], "baskets": count}
            for item, count in basket_frequency.items()
        ]
        item_frequency.sort(key=lambda row: (-row["baskets"], -row["records"], row["item"]))
        least_items = sorted(
            item_frequency, key=lambda row: (row["baskets"], row["records"], row["item"])
        )
        member_activity = [
            {"member": member, "baskets": count, "records": member_records[member]}
            for member, count in member_baskets.items()
        ]
        member_activity.sort(key=lambda row: (-row["baskets"], -row["records"], row["member"]))

        sizes = sorted(row["distinct_items"] for row in basket_sizes)
        q1 = self._quantile(sizes, 0.25)
        q3 = self._quantile(sizes, 0.75)
        size_statistics = {
            "count": len(sizes),
            "mean": mean(sizes) if sizes else None,
            "median": median(sizes) if sizes else None,
            "min": min(sizes) if sizes else None,
            "max": max(sizes) if sizes else None,
            "q1": q1,
            "q3": q3,
            "iqr": q3 - q1 if sizes else None,
            "stdev": stdev(sizes) if len(sizes) > 1 else None,
        }
        cumulative = 0
        distribution = []
        for size, count in sorted(Counter(sizes).items()):
            cumulative += count
            distribution.append({
                "size": size, "exact": count, "total": cumulative,
                "proportion": cumulative / len(sizes),
            })

        repeat_purchases = [
            {
                "member": member,
                "item": item,
                "dates": [day.isoformat() for day in sorted(dates)],
                "purchase_days": len(dates),
            }
            for (member, item), dates in purchase_dates.items()
            if len(dates) >= 2
        ]
        repeat_purchases.sort(
            key=lambda row: (-row["purchase_days"], row["member"], row["item"])
        )

        return {
            "summary": {
                "records": len(records),
                "members": len(member_records),
                "items": len(record_frequency),
                "baskets": len(baskets),
            },
            "item_frequency": item_frequency,
            "least_items": least_items,
            "member_activity": member_activity,
            "daily_activity": daily,
            "monthly_metrics": monthly,
            "monthly_activity": [
                {"month": row["month"], "baskets": row["baskets"]} for row in monthly
            ],
            "basket_sizes": basket_sizes,
            "size_statistics": size_statistics,
            "repeat_purchases": repeat_purchases,
            "size_distribution": distribution,
            "cover_95": next(
                (row["size"] for row in distribution if row["proportion"] >= 0.95), None
            ),
            "ecdf": [
                {"size": row["size"], "proportion": row["proportion"]} for row in distribution
            ],
        }
