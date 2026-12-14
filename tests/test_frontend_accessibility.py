"""Rendered HTML regression checks. Contrast and assistive technology need separate review."""

from collections import Counter
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.test.html import parse_html

from backend.domain import BasketRecord
from database.basket_repository import BasketRepository


def elements(node, *names):
    """Walk the Django HTML tree, including the root when it matches."""
    if not names or node.name in names:
        yield node
    for child in node.children:
        if not isinstance(child, str):
            yield from elements(child, *names)


def text(node):
    return " ".join(c if isinstance(c, str) else text(c) for c in node.children).strip()


def attr(node, name):
    return dict(node.attributes).get(name) or ""


class FrontendAccessibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.operator = get_user_model().objects.create_superuser("accessibility-review")
        repository = BasketRepository()
        # Two baskets contain milk. The other two give the milk/bread pair lift > 1.
        baskets = [("milk", "bread"), ("milk", "bread", "tea"), ("oats",), ("apples",)]
        records = [
            repository.add(BasketRecord("001", date(2026, 1, day), item))
            for day, items in enumerate(baskets, 1)
            for item in items
        ]
        cls.pk = records[0].record_id

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(self.operator)

    def check_page(self, response, status=200):
        self.assertEqual(response.status_code, status)
        page = parse_html(response.content.decode(response.charset))
        self.assertEqual(attr(page, "lang").lower().split("-")[0], "en")
        self.assertEqual(len(list(elements(page, "h1"))), 1)
        self.assertEqual([attr(n, "id") for n in elements(page, "main")], ["main-content"])
        self.assertTrue(
            any(attr(n, "href") == "#main-content" and text(n) for n in elements(page, "a")),
            "Missing skip link to main content",
        )
        ids = Counter(attr(n, "id") for n in elements(page) if "id" in dict(n.attributes))
        self.assertNotIn("", ids)
        self.assertEqual([key for key, count in ids.items() if count > 1], [], "Duplicate IDs")
        for node in elements(page):
            for name in ("for", "aria-labelledby", "aria-describedby", "aria-controls"):
                for ref in attr(node, name).split():
                    self.assertIn(ref, ids, f"Missing target of {name} on {node.name}")

        labels = [label for label in elements(page, "label") if text(label)]
        explicit = {attr(label, "for") for label in labels if attr(label, "for")}
        wrapped = [
            child for label in labels if not attr(label, "for")
            for child in elements(label, "input", "select", "textarea")
        ]
        for field in elements(page, "input", "select", "textarea"):
            if attr(field, "type") in {"hidden", "submit", "reset", "button"}:
                continue
            self.assertTrue(
                attr(field, "id") in explicit or any(field is child for child in wrapped),
                f"Missing visible label for {attr(field, 'name')}",
            )
        for image in elements(page, "img"):
            self.assertIn("alt", dict(image.attributes))
            if "/charts/" in attr(image, "src"):
                self.assertTrue(attr(image, "alt").strip())

        wrappers = [n for n in elements(page) if "table-wrap" in attr(n, "class").split()]
        for wrapper in wrappers:
            self.assertEqual(attr(wrapper, "tabindex"), "0")
            self.assertEqual(attr(wrapper, "role"), "region")
            self.assertTrue(attr(wrapper, "aria-label").strip())
        for table in elements(page, "table"):
            self.assertTrue(any(t is table for w in wrappers for t in elements(w, "table")))
            self.assertTrue(any(text(c) for c in elements(table, "caption")))
            headers = list(elements(table, "th"))
            self.assertTrue(headers)
            for header in headers:
                self.assertIn(attr(header, "scope"), {"col", "row", "colgroup", "rowgroup"})
        return page

    def test_sign_in_and_credentials(self):
        page = self.check_page(Client().get("/accounts/login/"))
        inputs = {attr(n, "name"): attr(n, "autocomplete") for n in elements(page, "input")}
        self.assertEqual(inputs["username"], "username")
        self.assertEqual(inputs["password"], "current-password")

    def test_records_import_and_sql(self):
        for path in (
            "/records/", "/records/add/", f"/records/{self.pk}/edit/",
            f"/records/{self.pk}/delete/", "/imports/", "/queries/",
        ):
            with self.subTest(path=path):
                page = self.check_page(self.client.get(path))
                if path in {"/records/", "/queries/"}:
                    self.assertTrue(list(elements(page, "table")))

    def test_filtered_overview_preserves_controls_and_chart_alternatives(self):
        filters = {
            "member_number": "001", "item_description": "milk", "item_exact": "on",
            "min_basket_size": "1", "max_basket_size": "3", "min_item_frequency": "1",
            "start_date": "2026-01-01", "end_date": "2026-01-04",
        }
        params = {"item": "milk", "min_shared_baskets": "1"}
        response = self.client.get("/analytics/", {**filters, **params})
        page = self.check_page(response)
        self.assertTrue(response.context["network"]["nodes"])
        self.assertEqual(response.context["analysis"]["summary"]["baskets"], 2)
        for target in ("histogram-data", "degree-data"):
            regions = [n for n in elements(page) if attr(n, "id") == target]
            self.assertEqual(len(regions), 1, target)
            self.assertTrue(any(text(cell) for cell in elements(regions[0], "td")), target)

        # Submit the rendered hidden values, including the normalised checkbox value.
        forms = [
            form for form in elements(page, "form")
            if any(attr(n, "name") == "item" for n in elements(form, "input"))
        ]
        self.assertEqual(len(forms), 1)
        hidden = [
            (attr(n, "name"), attr(n, "value")) for n in elements(forms[0], "input")
            if attr(n, "type") == "hidden" and attr(n, "name") in filters
        ]
        self.assertCountEqual([key for key, _ in hidden], list(filters))
        repeated = self.client.get("/analytics/", {**dict(hidden), **params})
        self.assertEqual(repeated.status_code, 200)
        self.assertEqual(
            repeated.context["filter_form"].criteria(), response.context["filter_form"].criteria()
        )

    def test_import_preview_with_accepted_and_rejected_rows(self):
        csv = b"Member_number,Date,itemDescription\n001,01-01-2026,milk\n002,bad-date,tea\n"
        with TemporaryDirectory() as temp, self.settings(STORAGE_DIR=Path(temp)):
            response = self.client.post("/imports/", {
                "action": "preview", "file": SimpleUploadedFile("review.csv", csv),
                "date_format": "%d-%m-%Y", "duplicate_policy": "preserve", "mode": "replace",
            })
            page = self.check_page(response)
            self.assertGreaterEqual(len(list(elements(page, "table"))), 2)
            inputs = {attr(n, "name") for n in elements(page, "input")}
            self.assertIn("confirm_replace", inputs)

    def test_empty_state_validation_and_error_pages(self):
        for path, status in (
            ("/analytics/?member_number=missing", 200),
            ("/analytics/?start_date=2026-01-02&end_date=2026-01-01", 400),
            ("/records/?min_basket_size=0", 400),
            ("/queries/?limit=0&query_name=overview", 400),
            ("/charts/unknown.svg", 404),
        ):
            with self.subTest(path=path):
                self.check_page(self.client.get(path), status)
