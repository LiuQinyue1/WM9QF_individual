"""Cross-check SQL against graph edges, monthly statistics and complete-basket exports."""

import csv
from datetime import date
from io import StringIO
from unittest.mock import patch
from urllib.parse import parse_qsl

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from backend.domain import BasketRecord, FilterCriteria
from backend.exceptions import ResourceLimitError, ValidationError
from backend.forms import FilterForm
from backend.services.analytics import BasketAnalytics
from backend.services.item_graph import ItemCooccurrenceGraph
from database.basket_repository import BasketRepository
from database.queries import run_query


class BasketScopeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = get_user_model().objects.create_superuser("basket-reviewer")
        repo = BasketRepository()
        for member, month, day, items in (
            ("A", 1, 1, ["whole milk", "whole milk", "bread", "tea"]),
            ("A", 1, 2, ["whole milk", "bread"]),
            ("A", 2, 1, ["oat milk", "bread", "bread"]),
            ("B", 1, 1, ["milk", "bread", "whole milk"]),
            ("B", 2, 1, ["coffee", "coffee"]),
            ("C", 1, 1, ["sugar"]),
        ):
            for item in items:
                repo.add(BasketRecord(member, date(2015, month, day), item))

    def setUp(self):
        self.repo = BasketRepository()
        cache.clear()
        self.addCleanup(cache.clear)

    def assert_rows(self, count, **kwargs):
        filters = FilterCriteria(**kwargs)
        with self.assertNumQueries(1):
            records = self.repo.all_records(filters)
        self.assertEqual(len(records), count)
        ids = [row.record_id for row in records]
        self.assertEqual(len(set(ids)), count)
        self.assertEqual([row[0] for row in run_query("filtered_records", filters).rows], ids)
        self.assertEqual(run_query("overview", filters).rows[0][3], count)
        return records

    def test_exact_item_selects_the_full_basket_and_partial_match_does_not_fan_out(self):
        self.assert_rows(12, item_description="milk")
        records = self.assert_rows(3, item_description="MILK", item_exact=True)
        self.assertEqual([row.item_description for row in records], ["milk", "bread", "whole milk"])
        self.assert_rows(0, item_description="MIL", item_exact=True)

    def test_distinct_size_bounds_are_inclusive_even_with_repeated_observations(self):
        self.assert_rows(3, max_basket_size=1)
        self.assert_rows(5, min_basket_size=2, max_basket_size=2)
        self.assert_rows(7, min_basket_size=3)
        self.assert_rows(0, min_basket_size=4)

    def test_frequency_counts_distinct_eligible_baskets_per_matching_item(self):
        self.assert_rows(12, min_item_frequency=4)  # bread
        self.assert_rows(9, item_description="milk", min_item_frequency=3)  # whole milk
        self.assert_rows(0, item_description="milk", min_item_frequency=4)
        self.assert_rows(0, item_description="milk", item_exact=True, min_item_frequency=2)
        self.assert_rows(0, member_number="A", item_description="milk", min_item_frequency=3)
        self.assert_rows(0, start_date=date(2015, 2, 1), min_item_frequency=2)
        self.assert_rows(0, min_basket_size=3, min_item_frequency=3)
        self.assert_rows(7, min_basket_size=3, min_item_frequency=2, item_description="milk")

    def test_all_pair_weights_and_months_agree_with_independent_python_analysis(self):
        for scope in (
            FilterCriteria(), FilterCriteria(member_number="A"),
            FilterCriteria(item_description="milk", min_item_frequency=3),
            FilterCriteria(item_description="milk", item_exact=True),
            FilterCriteria(max_basket_size=1), FilterCriteria(min_basket_size=4),
        ):
            with self.subTest(scope=scope):
                records = self.repo.all_records(scope)
                graph = ItemCooccurrenceGraph()
                graph.build(
                    (row.item_description for row in basket)
                    for basket in BasketAnalytics.group_baskets(records).values()
                )
                edges = [(a, b, weight) for a, neighbours in graph.adjacency.items()
                         for b, weight in neighbours.items() if a < b]
                edges.sort(key=lambda edge: (-edge[2], edge[0], edge[1]))
                self.assertEqual(run_query("common_pairs", scope).rows, edges)
                months = run_query("monthly_activity", scope).rows
                self.assertEqual(
                    [{"month": month, "baskets": count} for month, count, _, _ in months],
                    BasketAnalytics().analyse(records)["monthly_activity"],
                )
        pairs = run_query("common_pairs", FilterCriteria(), limit=1)
        self.assertEqual(pairs.rows, [("bread", "whole milk", 3)])
        self.assertTrue(pairs.truncated)
        self.assertEqual(run_query("monthly_activity", FilterCriteria()).rows,
                         [("2015-01", 4, 3, 10), ("2015-02", 2, 2, 5)])

    def test_pair_budget_is_checked_before_display_limit_and_after_filtering(self):
        with patch("database.queries.configured_limit", return_value=1):
            with self.assertRaises(ResourceLimitError):
                run_query("common_pairs", FilterCriteria(), limit=1)
            scope = FilterCriteria(start_date=date(2015, 2, 1))
            self.assertEqual(run_query("common_pairs", scope).rows, [("bread", "oat milk", 1)])

    def test_literal_wildcards_exact_search_and_parameter_binding(self):
        names = ("100% cocoa", "item_1", "path\\name", "' OR 1=1 --")
        for name in names:
            self.repo.add(BasketRecord("D", date(2015, 3, 1), name))
        expected = run_query("common_pairs", FilterCriteria(member_number="D")).rows
        self.assertEqual(len(expected), 6)
        for name in names:
            scope = FilterCriteria(item_description=name, item_exact=True, min_item_frequency=1)
            result = run_query("common_pairs", scope)
            self.assertNotIn(name, result.sql)
            self.assertEqual(result.rows, expected)
            self.assertEqual(len(self.repo.all_records(scope)), len(names))
        self.assert_rows(0, item_description="%", item_exact=True)

    def test_invalid_numeric_scopes_fail_for_both_entry_points(self):
        for fields in (
            {"min_basket_size": 3, "max_basket_size": 2}, {"min_item_frequency": False},
            {"min_basket_size": 0}, {"max_basket_size": -1}, {"min_item_frequency": 2**64},
            {"item_exact": "no"}, {"min_item_frequency": "2 OR 1=1"},
        ):
            with self.subTest(fields=fields):
                self.assertFalse(FilterForm(fields).is_valid())
                with self.assertRaises(ValidationError):
                    self.repo.all_records(FilterCriteria(**fields))
                with self.assertRaises(ValidationError):
                    run_query("monthly_activity", FilterCriteria(**fields))

    def test_filtered_records_overview_sql_and_download_share_the_same_selection(self):
        self.client.force_login(self.viewer)
        params = {"item_description": " WHOLE   Milk ", "item_exact": "on",
                  "min_basket_size": "3", "max_basket_size": "3", "min_item_frequency": "2"}
        result = self.client.get("/records/", params)
        self.assertEqual(result.context["page_obj"].paginator.count, 7)
        self.assertEqual(dict(parse_qsl(result.context["filter_query"])), params)
        overview = self.client.get("/analytics/", params)
        self.assertEqual(overview.context["analysis"]["summary"]["baskets"], 2)
        query = self.client.get("/queries/", {**params, "query_name": "monthly_activity"})
        self.assertEqual(query.context["result"].rows, [("2015-01", 2, 2, 7)])
        records = self.client.get("/exports/records/?" + result.context["filter_query"])
        rows = list(csv.DictReader(StringIO(records.content.decode("utf-8-sig"))))
        self.assertEqual(len(rows), 7)
        self.assertEqual(sum(row["itemDescription"] == "tea" for row in rows), 1)

    def test_invalid_and_repeated_parameters_never_fall_back_to_all_records(self):
        self.client.force_login(self.viewer)
        for path in ("/records/", "/analytics/", "/exports/members/", "/exports/summary/",
                     "/exports/records/", "/charts/items.svg", "/queries/?query_name=common_pairs&"):
            for params in ("min_basket_size=3&max_basket_size=2", "item_exact=on&item_exact=false",
                           "min_item_frequency=0", "item_exact=maybe"):
                with self.subTest(path=path, params=params):
                    response = self.client.get(path + ("" if "?" in path else "?") + params)
                    self.assertEqual(response.status_code, 400)
                    self.assertNotIn("Content-Disposition", response)
