"""Fixed SQL reports agree with repository selection and resist injection."""

from datetime import date

from django.test import TestCase

from backend.domain import BasketRecord, FilterCriteria
from backend.exceptions import ValidationError
from database.basket_repository import BasketRepository
from database.models import BasketItem, BasketTransaction, Item, Member
from database.queries import QUERY_CATALOG, run_query


class QueryTests(TestCase):
    def setUp(self):
        self.repository = BasketRepository()
        for member, day, item in [
            ("1001", date(2015, 1, 1), "whole milk"),
            ("1001", date(2015, 1, 1), "whole milk"),
            ("1001", date(2015, 1, 1), "bread"),
            ("1001", date(2015, 1, 2), "butter"),
            ("2002", date(2015, 1, 1), "whole milk"),
            ("2002", date(2015, 1, 1), "eggs"),
        ]:
            self.repository.add(BasketRecord(member, day, item))

    def test_overview_counts_observations_and_unique_baskets(self):
        result = run_query("overview", FilterCriteria())
        row = dict(zip(result.columns, result.rows[0]))
        self.assertEqual(row["record_count"], BasketItem.objects.count())
        self.assertEqual(row["basket_count"], BasketTransaction.objects.count())
        self.assertEqual(row["member_count"], Member.objects.count())
        self.assertEqual(row["item_count"], Item.objects.count())
        self.assertFalse(result.truncated)

    def test_grouped_reports_have_expected_semantics(self):
        frequency = run_query("item_frequency", FilterCriteria())
        self.assertEqual(frequency.rows[0], ("whole milk", 3, 2))
        members = run_query("member_activity", FilterCriteria())
        self.assertEqual(members.rows[0], ("1001", 2, 4, 3))
        daily = run_query("daily_activity", FilterCriteria())
        self.assertEqual([tuple(row[1:]) for row in daily.rows], [(2, 2, 5), (1, 1, 1)])
        baskets = run_query("basket_sizes", FilterCriteria())
        self.assertEqual([tuple(row[-2:]) for row in baskets.rows], [(3, 2), (2, 2), (1, 1)])

    def test_sql_filters_match_orm_including_whole_baskets(self):
        for filters in [
            FilterCriteria(), FilterCriteria(member_number="1001"),
            FilterCriteria(item_description="MILK"),
            FilterCriteria(start_date=date(2015, 1, 2)),
            FilterCriteria(end_date=date(2015, 1, 1)),
            FilterCriteria(member_number="1001", item_description="milk",
                           start_date=date(2015, 1, 1), end_date=date(2015, 1, 1)),
        ]:
            with self.subTest(filters=filters):
                orm_ids = [row.record_id for row in self.repository.all_records(filters)]
                sql_ids = [row[0] for row in run_query("filtered_records", filters).rows]
                self.assertEqual(sql_ids, orm_ids)
        selected = run_query("item_frequency", FilterCriteria(item_description="milk"))
        self.assertIn(("bread", 1, 1), selected.rows)

    def test_sql_input_is_bound_and_never_executed_as_sql(self):
        payload = "' OR 1=1; DROP TABLE items; --"
        for filters in (FilterCriteria(member_number=payload), FilterCriteria(item_description=payload)):
            result = run_query("filtered_records", filters)
            self.assertEqual(result.rows, [])
            self.assertNotIn(payload, result.sql)
            self.assertIn("%s", result.sql)
        self.assertEqual(BasketItem.objects.count(), 6)
        self.assertEqual(Item.objects.count(), 4)

    def test_like_wildcards_are_literal_for_both_sql_and_orm(self):
        for item in ("100% juice", "under_score", "back\\slash"):
            self.repository.add(BasketRecord(item, date(2015, 1, 3), item))
        for term in ("%", "_", "\\"):
            filters = FilterCriteria(item_description=term)
            sql_ids = [row[0] for row in run_query("filtered_records", filters).rows]
            orm_ids = [row.record_id for row in self.repository.all_records(filters)]
            self.assertEqual(sql_ids, orm_ids)
            self.assertEqual(len(sql_ids), 1)

    def test_limit_flags_truncation_without_changing_counts(self):
        result = run_query("filtered_records", FilterCriteria(), limit=2)
        self.assertEqual(len(result.rows), 2)
        self.assertTrue(result.truncated)
        self.assertEqual(result.parameters[-1], 3)
        overview = run_query("overview", FilterCriteria(), limit=1)
        self.assertEqual(dict(zip(overview.columns, overview.rows[0]))["record_count"], 6)
        self.assertFalse(overview.truncated)

    def test_catalogue_and_limits_reject_arbitrary_sql(self):
        for name in ("SELECT * FROM members", "overview; DROP TABLE members; --", ""):
            with self.assertRaises(ValidationError):
                run_query(name, FilterCriteria())
        for limit in (0, 2001, "200", True):
            with self.assertRaises(ValidationError):
                run_query("overview", FilterCriteria(), limit=limit)
        self.assertEqual(len(QUERY_CATALOG), 8)

    def test_empty_selection_has_zero_counts_and_no_grouped_rows(self):
        filters = FilterCriteria(member_number="unknown")
        overview = run_query("overview", filters)
        self.assertEqual(overview.rows[0][:4], (0, 0, 0, 0))
        for name in set(QUERY_CATALOG) - {"overview"}:
            self.assertEqual(run_query(name, filters).rows, [])

