"""Review regressions across rendered HTML, full exports, SQL and analysis."""

import csv
from datetime import date
from html.parser import HTMLParser
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from backend.domain import BasketRecord, FilterCriteria
from database.basket_repository import BasketRepository
from database.queries import run_query


class _DownloadLinks(HTMLParser):
    def __init__(self, response):
        super().__init__()
        self.links = []
        self.feed(response.content.decode("utf-8"))

    def handle_starttag(self, tag, attrs):
        href = dict(attrs).get("href", "")
        if tag == "a" and href.startswith("/exports/"):
            self.links.append(href)


def _csv(response):
    return list(csv.DictReader(StringIO(response.content.decode("utf-8-sig"))))


class ReviewFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(get_user_model().objects.create_superuser("reviewer"))
        self.repo = BasketRepository()
        for member, day, items in (
            ("1808", 1, ["whole milk", "bread", "bread"]),
            ("1808", 2, ["whole milk"]),
            ("1010", 1, ["bread"]),
            ("1010", 2, ["tea"]),
            ("1000", 1, ["tea"]),
            ("1000", 2, ["coffee"]),
        ):
            for item in items:
                self.repo.add(BasketRecord(member, date(2015, 1, day), item))

    def test_invalid_scope_never_offers_a_fallback_download(self):
        invalid = {"member_number": "1808", "start_date": "2015-12-01", "end_date": "2015-01-01"}
        for path in ("/records/", "/analytics/"):
            page = self.client.get(path, invalid)
            self.assertEqual(page.status_code, 400)
            self.assertFalse(_DownloadLinks(page).links)
            self.assertNotIn(b"Selected records", page.content)
            self.assertNotIn(b"0 records", page.content)
            self.assertNotIn(b"/charts/", page.content)
        for kind in ("records", "members", "summary"):
            response = self.client.get(f"/exports/{kind}/", invalid)
            self.assertEqual(response.status_code, 400)
            self.assertNotIn("Content-Disposition", response)

    def test_rendered_download_links_preserve_selection_including_empty_results(self):
        for params, count in (({}, 8), ({"member_number": "1808"}, 4),
                              ({"member_number": "0000"}, 0), ({"item_description": "milk"}, 4)):
            page = self.client.get("/records/", params)
            links = _DownloadLinks(page).links
            self.assertTrue(links)
            for href in links:
                self.assertEqual(len(_csv(self.client.get(href))), count)

    def test_legacy_warning_is_scoped_including_rows_after_first_page(self):
        for _ in range(51):
            self.repo.add(BasketRecord("5000", date(2015, 2, 1), "oranges"))
        old = self.repo.add(BasketRecord("5000", date(2015, 3, 1), "n/a"))
        page = self.client.get("/records/")
        self.assertContains(page, "1 existing record would fail CSV import")
        self.assertContains(page, f"Record {old.record_id}")
        self.assertNotContains(self.client.get("/records/?member_number=1808"), "would fail CSV")
        self.assertEqual(len(_csv(self.client.get("/exports/records/?mode=raw"))), 60)

    def test_member_export_sql_table_and_chart_agree_on_ties(self):
        expected = [("1808", 2, 4), ("1000", 2, 2), ("1010", 2, 2)]
        rows = run_query("member_activity", FilterCriteria()).rows
        self.assertEqual([tuple(row[:3]) for row in rows], expected)
        overview = self.client.get("/analytics/")
        members = overview.context["analysis"]["member_activity"]
        self.assertEqual([(m["member"], m["baskets"], m["records"]) for m in members], expected)
        exported = _csv(self.client.get("/exports/members/"))
        self.assertEqual(
            [(m["Member_number"], int(m["baskets"]), int(m["records"])) for m in exported],
            expected,
        )
        image = self.client.get("/charts/members.svg").content.decode()
        positions = [image.index(f"{member}: 2 baskets") for member, _, _ in expected]
        self.assertEqual(positions, sorted(positions))

    def test_member_download_in_overview_retains_complete_matching_baskets(self):
        page = self.client.get("/analytics/", {"item_description": "bread"})
        href, = [link for link in _DownloadLinks(page).links if link.startswith("/exports/members/")]
        self.assertEqual(_csv(self.client.get(href)), [
            {"Member_number": "1808", "baskets": "1", "records": "3"},
            {"Member_number": "1010", "baskets": "1", "records": "1"},
        ])

    def test_baseline_excludes_item_filter_but_honours_member_and_date(self):
        params = {"item": "Whole milk", "item_description": "whole milk", "min_shared_baskets": 1}
        page = self.client.get("/analytics/", params)
        self.assertEqual(page.context["analysis"]["summary"]["baskets"], 2)
        row = page.context["recommendations"][0]
        self.assertEqual((row["total_baskets"], row["source_baskets"], row["target_baskets"]), (6, 2, 2))
        self.assertEqual(row["lift"], 1.5)
        params.update(member_number="1808", end_date="2015-01-01")
        row = self.client.get("/analytics/", params).context["recommendations"][0]
        self.assertEqual((row["total_baskets"], row["lift"]), (1, 1.0))
        params.update(min_shared_baskets=2)
        self.assertFalse(self.client.get("/analytics/", params).context["recommendations"])

    def test_member_aggregation_budget_counts_observations_before_grouping(self):
        from backend.exceptions import ResourceLimitError

        with self.assertRaises(ResourceLimitError):
            self.repo.ranked_members(FilterCriteria(), 7)
        result = self.repo.ranked_members(FilterCriteria(min_basket_size=2), 3)
        self.assertEqual(result, [{"member": "1808", "baskets": 1, "records": 3}])

    def test_member_csv_requires_export_permission(self):
        self.client.logout()
        self.assertEqual(self.client.get("/exports/members/").status_code, 302)
        self.client.force_login(get_user_model().objects.create_user("no-rights"))
        self.assertEqual(self.client.get("/exports/members/").status_code, 403)
