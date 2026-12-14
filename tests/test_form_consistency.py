"""Regression checks for record editing, CSV round trips and recommendation input."""

from datetime import date
from html.parser import HTMLParser

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from backend.domain import BasketRecord
from backend.exceptions import ValidationError
from backend.services.basket_service import BasketService
from data_processing.cleaner import DataCleaner
from data_processing.loader import DataLoader
from data_processing.validators import csv_compatibility_issues
from database.basket_repository import BasketRepository
from database.models import AuditEvent, BasketItem


class _EditInputs(HTMLParser):
    """Collect the controls a browser can send back from the edit page."""

    def __init__(self):
        super().__init__()
        self.inputs = {}

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "input" and "name" in attributes:
            self.inputs[attributes["name"]] = attributes


class FormConsistencyTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(get_user_model().objects.create_superuser("review-operator"))
        self.repository = BasketRepository()
        self.row = self.repository.add(BasketRecord("0012", date(2015, 7, 21), "whole milk"))
        self.edit_url = f"/records/{self.row.record_id}/edit/"
        self.fields = {
            "member_number": "0012",
            "transaction_date": "2015-07-21",
            "item_description": "whole milk",
            "version": "1",
        }

    def test_edit_page_supplies_browser_date_and_accepts_an_item_only_change(self):
        response = self.client.get(self.edit_url)
        self.assertEqual(response.status_code, 200)
        page = _EditInputs()
        page.feed(response.content.decode())
        self.assertEqual(page.inputs["transaction_date"]["type"], "date")
        submitted = {name: page.inputs[name]["value"] for name in self.fields}
        self.assertEqual(submitted, self.fields)
        submitted["item_description"] = "Green tea"
        self.assertEqual(self.client.post(self.edit_url, submitted).status_code, 302)
        updated = self.repository.get(self.row.record_id)
        self.assertEqual(updated.transaction_date, self.row.transaction_date)
        self.assertEqual(updated.member_number, self.row.member_number)
        self.assertEqual(updated.item_description, "green tea")
        self.assertEqual(updated.version, 2)

    def test_add_and_edit_reject_missing_markers_without_writing(self):
        for path in ("/records/add/", self.edit_url):
            for field in ("member_number", "item_description"):
                for marker in ("N/A", " nAn ", "#N/A", "ＮＵＬＬ"):
                    with self.subTest(path=path, field=field, marker=marker):
                        response = self.client.post(path, {**self.fields, field: marker})
                        self.assertEqual(response.status_code, 200)
                        self.assertIn(field, response.context["form"].errors)
        self.assertEqual(BasketItem.objects.count(), 1)
        self.assertEqual(self.repository.get(self.row.record_id), self.row)
        self.assertFalse(AuditEvent.objects.exists())

    def test_legacy_rows_remain_readable_and_can_be_repaired(self):
        old = self.repository.add(BasketRecord("A B", date(2015, 7, 21), "n/a"))
        issues = csv_compatibility_issues(old.member_number, old.item_description)
        self.assertEqual(len(issues), 2)
        self.assertEqual(self.repository.get(old.record_id), old)
        path = f"/records/{old.record_id}/edit/"
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(self.client.post(path, self.fields).status_code, 302)
        repaired = self.repository.get(old.record_id)
        self.assertEqual(
            csv_compatibility_issues(repaired.member_number, repaired.item_description), ()
        )

    def test_service_cannot_bypass_csv_rules(self):
        for member, item in [("0012", "n/a"), ("NULL", "bread"), ("0012", "+total")]:
            with self.subTest(member=member, item=item), self.assertRaises(ValidationError):
                BasketService.validate(BasketRecord(member, self.row.transaction_date, item))

    def test_valid_manual_record_survives_raw_export_and_iso_import(self):
        response = self.client.post(
            "/records/add/",
            {**self.fields, "member_number": "0009", "item_description": "N/A brand,   Milk"},
        )
        self.assertEqual(response.status_code, 302)
        export = self.client.get("/exports/records/", {"mode": "raw", "member_number": "0009"})
        self.assertEqual(export.status_code, 200)
        result = DataCleaner("%Y-%m-%d").clean(DataLoader().load(export.content))
        self.assertEqual(result.rejected, [])
        self.assertEqual(len(result.records), 1)
        record = result.records[0]
        self.assertEqual(record.member_number, "0009")
        self.assertEqual(record.transaction_date, self.row.transaction_date)
        self.assertEqual(record.item_description, "n/a brand, milk")

    def test_recommendation_lookup_normalises_case_spaces_and_unicode(self):
        self.repository.add(BasketRecord("0012", self.row.transaction_date, "bread"))
        expected = self.client.get("/analytics/", {"item": "whole milk", "min_shared_baskets": 1})
        self.assertEqual(expected.status_code, 200)
        self.assertEqual(expected.context["recommendations"][0]["item"], "bread")
        for text in ("Whole Milk", "  ＷＨＯＬＥ   milk  "):
            with self.subTest(item=text):
                response = self.client.get("/analytics/", {"item": text, "min_shared_baskets": 1})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    response.context["recommendations"], expected.context["recommendations"]
                )

    def test_empty_recommendation_is_optional_but_invisible_characters_are_invalid(self):
        self.assertEqual(self.client.get("/analytics/", {"item": "   "}).status_code, 200)
        invalid = self.client.get("/analytics/", {"item": "whole\u200b milk"})
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("item", invalid.context["recommendation_form"].errors)
