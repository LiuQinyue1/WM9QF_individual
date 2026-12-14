"""Report and record endpoints must return complete results or explicit failures."""

import csv
from datetime import date
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from backend.config import CONFIG
from backend.domain import BasketRecord
from database.basket_repository import BasketRepository
from database.management.commands.setup_roles import configure_roles
from database.models import AuditEvent, BasketItem


class ReportBoundaryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.editor = get_user_model().objects.create_user("report-editor")
        cls.editor.groups.add(configure_roles()["Editor"])
        repo = BasketRepository()
        for member, item in (("01", "tea"), ("01", "milk"), ("02", "jam")):
            repo.add(BasketRecord(member, date(2024, 1, 1), item))

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.editor)

    def test_over_budget_never_offers_partial_results_or_logs_a_download(self):
        paths = ("/analytics/", "/charts/items.svg", "/exports/records/",
                 "/exports/members/", "/exports/summary/")
        with patch.dict(CONFIG["limits"], analysis_rows=2):
            for path in paths:
                with self.subTest(path=path):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 413)
                    self.assertFalse(response.has_header("Content-Disposition"))
                    self.assertTrue(response["Content-Type"].startswith("text/html"))
            self.assertFalse(AuditEvent.objects.filter(action__endswith="_exported").exists())
            self.assertEqual(BasketItem.objects.count(), 3)

    def test_narrowing_to_exactly_the_budget_keeps_every_item_in_the_basket(self):
        with patch.dict(CONFIG["limits"], analysis_rows=2):
            self.assertEqual(self.client.get("/exports/records/").status_code, 413)
            filters = {"item_description": "tea"}
            response = self.client.get("/exports/records/", {**filters, "mode": "raw"})
            self.assertEqual(response.status_code, 200)
            rows = list(csv.DictReader(StringIO(response.content.decode("utf-8-sig"))))
            self.assertCountEqual([row["itemDescription"] for row in rows], ["tea", "milk"])
            self.assertEqual({row["Member_number"] for row in rows}, {"01"})
            event = AuditEvent.objects.get(action="records_exported")
            self.assertEqual(event.details, {"mode": "raw", "rows": 2})
            self.assertContains(self.client.get("/charts/items.svg", filters), "milk")
            self.assertContains(self.client.get("/analytics/", filters), "milk")

    def test_pair_budget_is_enforced_before_the_sql_display_limit(self):
        BasketRepository().add(BasketRecord("02", date(2024, 1, 1), "coffee"))
        params = {"query_name": "common_pairs", "limit": 1}
        with patch.dict(CONFIG["limits"], graph_pair_operations=1):
            response = self.client.get("/queries/", params)
            self.assertContains(response, "Too many item pairs", status_code=400)
            self.assertNotContains(response, "<td>milk</td>", status_code=400)
            narrowed = self.client.get("/queries/", {**params, "member_number": "01"})
            self.assertContains(
                narrowed, "<tr><td>milk</td><td>tea</td><td>1</td></tr>", html=True
            )

    def test_ambiguous_or_unavailable_reports_do_not_fall_back_to_other_data(self):
        for path in (
            "/queries/?query_name=overview&query_name=common_pairs",
            "/queries/?query_name=overview&extra=value",
            "/exports/rejected/?source=preview&source=last",
            "/exports/rejected/",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.has_header("Content-Disposition"))
        self.assertFalse(AuditEvent.objects.filter(action__endswith="_exported").exists())

    def test_following_an_edit_or_delete_link_after_removal_returns_404(self):
        row = BasketItem.objects.get(item__name="tea")
        edit = f"/records/{row.pk}/edit/"
        delete = f"/records/{row.pk}/delete/"
        self.assertRedirects(self.client.post(delete, {"version": row.version}), "/records/")
        for path in (edit, delete):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 404)
                self.assertEqual(self.client.post(path, {"version": row.version}).status_code, 404)
        self.assertEqual(BasketItem.objects.count(), 2)
        self.assertEqual(AuditEvent.objects.filter(action="record_deleted").count(), 1)
