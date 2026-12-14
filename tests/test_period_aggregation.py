"""Activity totals and basket sizes must be independent of the display layer."""

from datetime import date
from unittest import TestCase

from backend.domain import BasketRecord
from backend.exceptions import ValidationError
from backend.services.analytics import BasketAnalytics
from frontend.activity import activity_data
from frontend.dashboard import dashboard_data


class PeriodAggregationTests(TestCase):
    def setUp(self):
        self.records = [
            BasketRecord("A", date(2026, 1, 4), "tea"),
            BasketRecord("B", date(2026, 1, 4), "tea"),
            BasketRecord("A", date(2025, 12, 29), "tea"),
            BasketRecord("A", date(2025, 12, 29), "bread"),
            BasketRecord("A", date(2025, 12, 29), "tea"),
            BasketRecord("A", date(2026, 1, 2), "fruit"),
            BasketRecord("B", date(2026, 3, 1), "fruit"),
        ]
        self.analysis = BasketAnalytics().analyse(self.records)

    def periods(self, unit, **window):
        return BasketAnalytics.period_activity(
            self.records, self.analysis["daily_activity"], unit, **window
        )

    def test_iso_week_merges_dates_across_years_and_preserves_repeats(self):
        self.assertEqual(self.periods("week")[0], {
            "date": date(2025, 12, 29), "records": 6, "baskets": 4, "members": 2, "items": 3,
        })

    def test_partial_period_clips_both_ends_before_counting(self):
        rows = self.periods("week", start=date(2025, 12, 30), end=date(2026, 1, 2))
        self.assertEqual(rows, [{
            "date": date(2025, 12, 29), "records": 1, "baskets": 1, "members": 1, "items": 1,
        }])
        self.assertEqual(self.periods("month", start=date(2027, 1, 1)), [])
        self.assertEqual(self.analysis["summary"]["records"], 7)

    def test_monthly_metrics_match_activity_without_filling_missing_months(self):
        monthly = self.analysis["monthly_metrics"]
        self.assertEqual([row["month"] for row in monthly], ["2025-12", "2026-01", "2026-03"])
        self.assertEqual(monthly[1], {
            "month": "2026-01", "records": 3, "baskets": 3, "members": 2, "items": 2,
        })
        self.assertEqual(self.analysis["monthly_activity"], [
            {"month": row["month"], "baskets": row["baskets"]} for row in monthly
        ])
        self.assertEqual(self.periods("year")[1], {
            "date": date(2026, 1, 1), "records": 4, "baskets": 4, "members": 2, "items": 2,
        })

    def test_default_plot_and_cards_need_no_second_record_scan(self):
        rows = iter(self.records)
        dashboard = dashboard_data(rows, self.analysis)
        result = activity_data(rows, self.analysis, dashboard, "month", "all", None)
        self.assertEqual(list(rows), self.records)
        for actual, expected in zip(result["rows"], self.periods("month"), strict=True):
            self.assertEqual({key: actual[key] for key in expected}, expected)

    def test_coverage_threshold_is_first_size_reaching_95_percent(self):
        records = [BasketRecord(str(n), date(2026, 1, 1), "tea") for n in range(20)]
        records.append(BasketRecord("0", date(2026, 1, 1), "milk"))
        result = BasketAnalytics().analyse(records)
        self.assertEqual(result["size_distribution"], [
            {"size": 1, "exact": 19, "total": 19, "proportion": 0.95},
            {"size": 2, "exact": 1, "total": 20, "proportion": 1.0},
        ])
        self.assertEqual(result["cover_95"], 1)

    def test_empty_selection_and_invalid_unit(self):
        result = BasketAnalytics().analyse([])
        self.assertEqual(result["monthly_metrics"], [])
        self.assertEqual(result["size_distribution"], [])
        self.assertIsNone(result["cover_95"])
        with self.assertRaises(ValidationError):
            self.periods("quarter")
