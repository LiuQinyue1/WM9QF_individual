"""Hand-computed metric checks, including duplicate and empty-data cases."""

import unittest
from datetime import date

from backend.domain import BasketRecord
from backend.services.analytics import BasketAnalytics


class BasketAnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            BasketRecord("001", date(2026, 1, 1), "milk"),
            BasketRecord("001", date(2026, 1, 1), "milk"),
            BasketRecord("001", date(2026, 1, 1), "bread"),
            BasketRecord("001", date(2026, 2, 1), "milk"),
            BasketRecord("002", date(2026, 1, 1), "eggs"),
        ]

    def test_metrics_distinguish_records_baskets_and_distinct_items(self):
        analysis = BasketAnalytics().analyse(self.records)
        self.assertEqual(analysis["summary"], {"records": 5, "members": 2, "items": 3, "baskets": 3})
        self.assertEqual(analysis["item_frequency"][0], {"item": "milk", "records": 3, "baskets": 2})
        self.assertEqual(analysis["member_activity"][0], {"member": "001", "baskets": 2, "records": 4})
        first_basket = analysis["basket_sizes"][0]
        self.assertEqual((first_basket["records"], first_basket["distinct_items"]), (3, 2))
        self.assertEqual(analysis["daily_activity"], [
            {"date": "2026-01-01", "baskets": 2}, {"date": "2026-02-01", "baskets": 1}
        ])
        self.assertEqual(analysis["monthly_activity"], [
            {"month": "2026-01", "baskets": 2}, {"month": "2026-02", "baskets": 1}
        ])

    def test_repeat_purchase_requires_distinct_dates(self):
        repeats = BasketAnalytics().analyse(self.records)["repeat_purchases"]
        self.assertEqual(repeats, [{
            "member": "001", "item": "milk", "dates": ["2026-01-01", "2026-02-01"], "purchase_days": 2
        }])

    def test_statistics_and_ecdf_use_distinct_item_sizes(self):
        analysis = BasketAnalytics().analyse(self.records)
        statistics = analysis["size_statistics"]
        self.assertEqual(statistics["count"], 3)
        self.assertAlmostEqual(statistics["mean"], 4 / 3)
        self.assertEqual(statistics["median"], 1)
        self.assertEqual((statistics["q1"], statistics["q3"], statistics["iqr"]), (1, 1.5, 0.5))
        self.assertEqual(analysis["ecdf"], [
            {"size": 1, "proportion": 2 / 3}, {"size": 2, "proportion": 1.0}
        ])

    def test_empty_and_single_basket_have_defined_edge_behaviour(self):
        empty = BasketAnalytics().analyse([])
        self.assertEqual(empty["summary"], {"records": 0, "members": 0, "items": 0, "baskets": 0})
        self.assertIsNone(empty["size_statistics"]["mean"])
        self.assertIsNone(empty["size_statistics"]["stdev"])
        self.assertEqual(empty["ecdf"], [])
        single = BasketAnalytics().analyse(self.records[:1])
        self.assertIsNone(single["size_statistics"]["stdev"])
        self.assertEqual(single["size_statistics"]["iqr"], 0)

    def test_input_is_not_reordered_and_output_is_deterministic(self):
        original = list(reversed(self.records))
        copy = list(original)
        first = BasketAnalytics().analyse(original)
        self.assertEqual(original, copy)
        self.assertEqual(first, BasketAnalytics().analyse(self.records))
        self.assertEqual([row["item"] for row in first["least_items"][:2]], ["bread", "eggs"])
