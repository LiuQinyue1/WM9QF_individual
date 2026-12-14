"""Regression checks for page selection, chart controls and accessible numeric detail."""

import re
from datetime import date, timedelta
from unittest.mock import patch
from xml.etree import ElementTree

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.test.html import parse_html

from backend.config import CONFIG
from backend.domain import BasketRecord
from database.basket_repository import BasketRepository
from frontend.activity import activity_data, window_start
from tests.test_frontend_accessibility import attr, elements, text


class StudioControlTests(TestCase):
    filters = {
        "member_number": "001", "item_description": "milk", "item_exact": "on",
        "min_basket_size": "1", "max_basket_size": "2", "min_item_frequency": "2",
        "start_date": "2025-12-29", "end_date": "2026-01-04",
    }

    @classmethod
    def setUpTestData(cls):
        cls.operator = get_user_model().objects.create_superuser("control-review")
        repository = BasketRepository()
        # The Monday and Sunday of ISO week 1 fall in different calendar years.
        # The repeated milk is a second record but contributes no extra basket or item.
        for member, day, items in (
            ("001", "2025-12-28", ["oats"]),
            ("001", "2025-12-29", ["milk", "milk", "bread"]),
            ("001", "2026-01-04", ["milk"]),
            ("002", "2026-01-04", ["bread", "coffee"]),
            ("002", "2026-01-05", ["milk", "coffee"]),
            ("001", "2026-03-02", ["bread"]),
        ):
            for item in items:
                repository.add(BasketRecord(member, date.fromisoformat(day), item))

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.operator)

    @patch.dict(CONFIG["limits"], page_size=2)
    def test_page_jump_preserves_all_filters_and_reaches_last_page(self):
        first = self.client.get("/records/", self.filters)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.context["page_obj"].paginator.num_pages, 2)
        page = parse_html(first.content.decode(first.charset))
        forms = [f for f in elements(page, "form") if "page-jump" in attr(f, "class").split()]
        self.assertEqual(len(forms), 1)
        form = forms[0]
        self.assertIn(attr(form, "method").lower(), {"", "get"})
        fields = list(elements(form, "input"))
        jumps = [n for n in fields if attr(n, "name") == "page"]
        self.assertEqual(len(jumps), 1)
        self.assertEqual([attr(jumps[0], k) for k in ("type", "min", "max")], ["number", "1", "2"])
        hidden = [
            (attr(n, "name"), attr(n, "value")) for n in fields if attr(n, "type") == "hidden"
        ]
        self.assertCountEqual([key for key, _ in hidden], list(self.filters))
        last = self.client.get(attr(form, "action") or "/records/", {**dict(hidden), "page": "2"})
        self.assertEqual(last.status_code, 200)
        self.assertEqual(
            last.context["filter_form"].criteria(), first.context["filter_form"].criteria()
        )
        self.assertEqual(last.context["page_obj"].number, 2)
        self.assertEqual([row.item.name for row in last.context["page_obj"]], ["bread", "milk"])

    @patch.dict(CONFIG["limits"], page_size=2)
    def test_page_bounds_are_checked_on_the_server(self):
        for page in ("-1", "0", "2.5", "not-a-page", "3", "10001"):
            with self.subTest(page=page):
                result = self.client.get("/records/", {**self.filters, "page": page})
                self.assertIn(result.status_code, (400, 404))

    def test_member_and_item_rankings_match_their_charts(self):
        repository = BasketRepository()
        for number in range(22):
            repository.add(BasketRecord(f"M{number:02}", date(2026, 4, 1), f"fruit{number:02}"))
        response = self.client.get("/analytics/")
        self.assertEqual(response.status_code, 200)
        page = parse_html(response.content.decode(response.charset))
        for kind, series, key, limit in (
            ("members", "member_activity", "member", 20),
            ("items", "item_frequency", "item", 10),
        ):
            with self.subTest(chart=kind):
                rows = response.context["analysis"][series]
                self.assertGreater(len(rows), limit)
                expected = [row[key] for row in rows[:limit]]
                tables = [
                    [text(th) for th in elements(t, "th") if attr(th, "scope") == "row"]
                    for t in elements(page, "table")
                ]
                self.assertIn(expected, tables)
                chart = self.client.get(f"/charts/{kind}.svg")
                self.assertEqual(chart.status_code, 200)
                root = ElementTree.fromstring(chart.content)
                titles = root.findall(".//{*}rect/{*}title")
                self.assertEqual([t.text.split(":")[0] for t in titles], expected)

    def check_activity(self, params, unit, expected):
        response = self.client.get("/analytics/", params)
        self.assertEqual(response.status_code, 200)
        activity = response.context["activity"]
        self.assertEqual(activity["unit"], unit)
        keys = ("label", "baskets", "members", "records", "items")
        for row in activity["rows"]:
            self.assertIsInstance(row["label"], str)
            for key in keys[1:]:
                self.assertIs(type(row[key]), int, key)
        self.assertEqual([tuple(row[key] for key in keys) for row in activity["rows"]], expected)
        return response.context

    def test_observed_intervals_and_iso_week_boundaries(self):
        # Each tuple gives label, baskets, distinct members, records, distinct products.
        periods = {
            "day": [
                ("2025-12-28", 1, 1, 1, 1), ("2025-12-29", 1, 1, 3, 2),
                ("2026-01-04", 2, 2, 3, 3), ("2026-01-05", 1, 1, 2, 2),
                ("2026-03-02", 1, 1, 1, 1),
            ],
            "week": [
                ("2025-W52", 1, 1, 1, 1), ("2026-W01", 3, 2, 6, 3),
                ("2026-W02", 1, 1, 2, 2), ("2026-W10", 1, 1, 1, 1),
            ],
            "month": [
                ("2025-12", 2, 1, 4, 3), ("2026-01", 3, 2, 5, 3), ("2026-03", 1, 1, 1, 1),
            ],
            "year": [("2025", 2, 1, 4, 3), ("2026", 4, 2, 6, 3)],
        }
        self.check_activity({}, "month", periods["month"])
        for unit, expected in periods.items():
            with self.subTest(interval=unit):
                context = self.check_activity({"interval": unit}, unit, expected)
                self.assertEqual(
                    context["analysis"]["summary"],
                    {"records": 10, "baskets": 6, "members": 2, "items": 4},
                )

    def test_interval_preserves_complete_matching_baskets_and_filter_values(self):
        original = self.client.get("/analytics/", self.filters)
        context = self.check_activity(
            {**self.filters, "interval": "week"}, "week", [("2026-W01", 2, 1, 4, 2)]
        )
        self.assertEqual(
            context["filter_form"].criteria(), original.context["filter_form"].criteria()
        )
        self.assertEqual(context["analysis"]["summary"], original.context["analysis"]["summary"])

    def test_unsupported_interval_is_rejected(self):
        self.assertEqual(self.client.get("/analytics/", {"interval": "quarter"}).status_code, 400)

    def test_help_references_resolve_and_ecdf_values_are_percentages(self):
        response = self.client.get("/analytics/")
        self.assertEqual(response.status_code, 200)
        page = parse_html(response.content.decode(response.charset))
        triggers = [n for n in elements(page) if "help-trigger" in attr(n, "class").split()]
        self.assertTrue(triggers)
        for trigger in triggers:
            refs = attr(trigger, "aria-describedby").split()
            self.assertTrue(refs)
            targets = [n for n in elements(page) if attr(n, "id") in refs]
            self.assertCountEqual([attr(n, "id") for n in targets], refs)
            self.assertTrue(any(attr(n, "role") == "tooltip" and text(n) for n in targets))
        # Three one-item baskets and three two-item baskets give 50% and 100%.
        percentages = [
            [float(m.group(1)) for n in elements(table, "td")
             if (m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", text(n)))]
            for table in elements(page, "table")
        ]
        self.assertIn([50.0, 100.0], percentages)

    def test_trailing_ranges_are_chart_only_and_follow_the_last_selected_date(self):
        for window, first, count in [
            ("day", "2026-01-05", 1), ("week", "2025-12-30", 3),
            ("month", "2025-12-06", 5), ("year", "2025-01-06", 5),
        ]:
            with self.subTest(window=window):
                result = self.client.get("/analytics/", {
                    "interval": "day", "window": window, "end_date": "2026-01-15",
                    "min_shared_baskets": "1", "item": "milk",
                })
                self.assertEqual(result.status_code, 200)
                activity = result.context["activity"]
                self.assertEqual(activity["start"], max(date(2025, 12, 28), date.fromisoformat(first)))
                self.assertEqual(activity["end"], date(2026, 1, 5))
                self.assertEqual(sum(row["baskets"] for row in activity["rows"]), count)
                self.assertEqual(result.context["analysis"]["summary"]["baskets"], 5)
                self.assertEqual(result.context["filter_query"], "end_date=2026-01-15")
                self.assertEqual(result.context["source_item"], "milk")
                dom = parse_html(result.content.decode())
                links = [attr(a, "href") for a in elements(dom, "a")
                         if attr(a, "href").endswith("#activity")]
                self.assertEqual(len(links), 9)
                for link in links:
                    self.assertIn("item=milk", link)
                    self.assertIn("end_date=2026-01-15", link)
                    self.assertIn("min_shared_baskets=1", link)
        self.assertEqual(self.client.get("/analytics/?window=two").status_code, 400)
        self.assertEqual(self.client.get("/analytics/?interval=day&interval=year").status_code, 400)
        empty = self.client.get("/analytics/?window=week&member_number=absent")
        self.assertEqual(empty.status_code, 200)
        self.assertEqual(empty.context["activity"]["rows"], [])

    def test_rollover_and_leap_windows(self):
        self.assertEqual(window_start(date(2024, 3, 31), "month"), date(2024, 3, 1))
        self.assertEqual(window_start(date(2024, 2, 29), "year"), date(2023, 3, 1))
        self.assertEqual(window_start(date(2026, 1, 15), "month"), date(2025, 12, 16))
        for window in ("day", "week", "month", "year", "all"):
            self.assertEqual(window_start(date.min, window), date.min)

    def test_dense_activity_chart_keeps_all_daily_data_on_exact_pages(self):
        start = date(2024, 1, 1)
        dates = [start + timedelta(days=i) for i in range(731)]
        records = [BasketRecord("A", d, "bread") for d in dates]
        analysis = {"daily_activity": [{"date": d.isoformat(), "baskets": 1} for d in dates]}
        data = activity_data(records, analysis, {"start": start, "end": dates[-1]}, "day", "all", "8")
        self.assertEqual(len(data["rows"]), 731)
        self.assertEqual(len(data["page"]), 31)
        self.assertEqual(data["page"][0]["date"], dates[700])
        self.assertEqual(data["page"][30]["date"], dates[-1])
        self.assertTrue(data["expanded"])

    def test_cumulative_share_distinguishes_exact_and_running_counts(self):
        data = self.client.get("/analytics/").context["dashboard"]
        self.assertEqual(data["cover_95"], 2)
        self.assertEqual(data["cumulative"], [
            {"size": 1, "total": 3, "exact": 3, "percent": 50.0},
            {"size": 2, "total": 6, "exact": 3, "percent": 100.0},
        ])
