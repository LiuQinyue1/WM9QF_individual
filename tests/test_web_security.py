"""Exercise browser-facing authentication, authorisation and input boundaries."""

from datetime import date
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import Client, TestCase, override_settings

from backend.domain import BasketRecord
from database.basket_repository import BasketRepository
from database.models import BasketItem, ImportBatch, Item


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class WebSecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.operator = get_user_model().objects.create_superuser("operator", password="test-password")
        self.viewer = get_user_model().objects.create_user("viewer", password="test-password")
        self.viewer.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="database", codename__in=["view_basketitem", "export_basketitem"],
        ))
        self.row = BasketRepository().add(BasketRecord("1001", date(2015, 1, 1), "milk"))
        self.record_data = {
            "member_number": "2002", "transaction_date": "2015-01-02",
            "item_description": "bread", "version": 1,
        }

    def test_anonymous_users_cannot_read_or_write_private_data(self):
        for path in ("/records/", "/imports/", "/analytics/", "/queries/",
                     "/exports/records/", "/exports/summary/", "/exports/rejected/", "/charts/items.svg"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 302)
                self.assertTrue(response.url.startswith("/accounts/login/"))
        response = self.client.post("/records/add/", self.record_data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 1)

    def test_viewer_cannot_bypass_write_permissions_by_posting_directly(self):
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.get("/records/").status_code, 200)
        self.assertEqual(self.client.get("/exports/records/").status_code, 200)
        for path, data in (
            ("/records/add/", self.record_data),
            (f"/records/{self.row.record_id}/edit/", self.record_data),
            (f"/records/{self.row.record_id}/delete/", {"version": 1}),
            ("/imports/", {"action": "commit", "token": "forged"}),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.post(path, data).status_code, 403)
        self.assertEqual(BasketItem.objects.count(), 1)
        self.assertEqual(BasketItem.objects.get().version, 1)

    def test_account_without_permissions_cannot_read_downloads(self):
        outsider = get_user_model().objects.create_user("outsider")
        self.client.force_login(outsider)
        for path in ("/records/", "/analytics/", "/queries/", "/exports/records/", "/charts/items.svg"):
            self.assertEqual(self.client.get(path).status_code, 403)

    def test_csrf_is_required_for_login_and_authenticated_crud(self):
        browser = Client(enforce_csrf_checks=True)
        self.assertEqual(browser.post("/accounts/login/", {"username": "operator", "password": "test-password"}).status_code, 403)
        self.assertEqual(browser.get("/accounts/login/").status_code, 200)
        token = browser.cookies["csrftoken"].value
        response = browser.post("/accounts/login/", {
            "username": "operator", "password": "test-password", "csrfmiddlewaretoken": token,
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(browser.post("/records/add/", self.record_data).status_code, 403)
        browser.get("/records/add/")
        token = browser.cookies["csrftoken"].value
        response = browser.post("/records/add/", {**self.record_data, "csrfmiddlewaretoken": token})
        self.assertEqual(response.status_code, 302)
        created = BasketItem.objects.exclude(pk=self.row.record_id).get()
        self.assertEqual(browser.post(f"/records/{created.pk}/edit/", self.record_data).status_code, 403)
        self.assertEqual(browser.post(f"/records/{created.pk}/delete/", {"version": 1}).status_code, 403)
        response = browser.post(f"/records/{created.pk}/delete/", {"version": 1, "csrfmiddlewaretoken": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 1)

    def test_get_delete_only_displays_confirmation(self):
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get(f"/records/{self.row.record_id}/delete/").status_code, 200)
        self.assertEqual(BasketItem.objects.count(), 1)

    def test_record_html_is_escaped_and_sql_text_remains_data(self):
        self.client.force_login(self.operator)
        payload = "<script>alert(1)</script>"
        response = self.client.post("/records/add/", {**self.record_data, "item_description": payload})
        self.assertEqual(response.status_code, 302)
        page = self.client.get("/records/")
        self.assertContains(page, "&lt;script&gt;alert(1)&lt;/script&gt;")
        self.assertNotContains(page, payload)
        injection = "' OR 1=1 --"
        response = self.client.post("/records/add/", {**self.record_data, "member_number": injection})
        self.assertIn("member_number", response.context["form"].errors)
        self.assertEqual(BasketItem.objects.count(), 2)
        # Records written with the previous identifier policy must still be queryable as data.
        BasketRepository().add(BasketRecord(injection, date(2015, 1, 2), "bread"))
        page = self.client.get("/records/", {"member_number": injection})
        self.assertEqual(page.context["page_obj"].paginator.count, 1)
        self.assertEqual(Item.objects.count(), 3)

    def test_unknown_sql_query_and_ambiguous_parameters_are_rejected(self):
        self.client.force_login(self.operator)
        response = self.client.get("/queries/", {"query_name": "overview; DROP TABLE members; --"})
        self.assertEqual(response.status_code, 400)
        for path in ("/records/?member_number=1001&member_number=2002", "/records/?sql=DROP+TABLE+items"):
            self.assertEqual(self.client.get(path).status_code, 400)
        response = self.client.post("/records/add/", {**self.record_data, "is_superuser": "true"})
        self.assertIn(response.status_code, (200, 400))
        self.assertEqual(BasketItem.objects.count(), 1)

    def test_bad_upload_extensions_and_size_are_rejected_before_import(self):
        self.client.force_login(self.operator)
        content = b"Member_number,Date,itemDescription\n1001,01-01-2015,milk\n"
        base = {"action": "preview", "date_format": "%d-%m-%Y", "duplicate_policy": "preserve", "mode": "append"}
        response = self.client.post("/imports/", {**base, "file": SimpleUploadedFile("attack.html", content)})
        self.assertIn(response.status_code, (200, 400))
        self.assertNotIn("pending_import", self.client.session)
        with patch("backend.forms.limit", return_value=8):
            response = self.client.post("/imports/", {**base, "file": SimpleUploadedFile("large.csv", content)})
        self.assertIn(response.status_code, (200, 400))
        self.assertNotIn("pending_import", self.client.session)
        self.assertFalse(ImportBatch.objects.exists())

    def test_private_files_have_no_public_download_route(self):
        for path in ("/storage/database/baskets.sqlite3", "/storage/raw/example.csv",
                     "/storage/logs/application.log", "/static/../storage/database/baskets.sqlite3"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_security_headers_and_authenticated_cache_policy(self):
        response = self.client.get("/accounts/login/")
        self.assertIn("default-src 'self'", response["Content-Security-Policy"])
        self.assertIn("object-src 'none'", response["Content-Security-Policy"])
        self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        self.assertEqual(response["X-Frame-Options"], "DENY")
        self.assertEqual(response["Cache-Control"], "no-store")
        self.client.force_login(self.operator)
        self.assertEqual(self.client.get("/records/")["Cache-Control"], "no-store")

    @override_settings(RATE_LIMITS={"analysis": 1})
    def test_rate_limit_returns_429_and_does_not_trust_forwarded_address(self):
        self.client.force_login(self.operator)
        first = self.client.get("/analytics/", HTTP_X_FORWARDED_FOR="203.0.113.1")
        second = self.client.get("/analytics/", HTTP_X_FORWARDED_FOR="203.0.113.2")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second["Retry-After"], "60")

    def test_role_setup_is_idempotent_and_permissions_are_explicit(self):
        call_command("setup_roles", stdout=StringIO())
        call_command("setup_roles", stdout=StringIO())
        self.assertEqual(Group.objects.filter(name__in=("Viewer", "Editor")).count(), 2)
        viewer_codes = set(Group.objects.get(name="Viewer").permissions.values_list("codename", flat=True))
        editor_codes = set(Group.objects.get(name="Editor").permissions.values_list("codename", flat=True))
        self.assertEqual(viewer_codes, {"view_basketitem", "export_basketitem"})
        self.assertEqual(editor_codes, {f"{action}_basketitem" for action in ("view", "export", "add", "change", "delete", "import")})

    def test_set_role_preserves_unrelated_groups_and_replaces_application_role(self):
        other = Group.objects.create(name="Other project")
        self.viewer.groups.add(other)
        call_command("set_role", "viewer", "Editor", stdout=StringIO())
        call_command("set_role", "viewer", "Viewer", stdout=StringIO())
        call_command("set_role", "viewer", "Viewer", stdout=StringIO())
        self.assertEqual(set(self.viewer.groups.values_list("name", flat=True)), {"Other project", "Viewer"})

