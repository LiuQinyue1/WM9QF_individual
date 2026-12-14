"""Browser workflows connect import, records, analyses, reports and exports."""

import csv
import re
from datetime import date
from html import unescape
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings

from backend.domain import BasketRecord
from database.basket_repository import BasketRepository
from database.models import AuditEvent, BasketItem, ImportBatch, ImportOperation


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class WorkflowTests(TestCase):
    CSV = (
        b"Member_number,Date,itemDescription\n"
        b"1001,01-01-2015, Milk \n"
        b"1001,01-01-2015,milk\n"
        b"1001,01-01-2015,bread\n"
        b"2002,02-01-2015,eggs\n"
        b"3003,not-a-date,butter\n"
    )

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        directory = TemporaryDirectory(prefix="basket-workflow-")
        self.addCleanup(directory.cleanup)
        self.storage = Path(directory.name)
        for name in ("raw", "staging", "processed", "database", "exports", "logs"):
            (self.storage / name).mkdir()
        storage_override = override_settings(STORAGE_DIR=self.storage)
        storage_override.enable()
        self.addCleanup(storage_override.disable)
        self.operator = get_user_model().objects.create_superuser("operator", password="test-password")
        self.client.force_login(self.operator)

    def preview(self, content=None, *, policy="preserve", mode="append", name="groceries.csv"):
        response = self.client.post("/imports/", {
            "action": "preview", "file": SimpleUploadedFile(name, self.CSV if content is None else content, content_type="text/csv"),
            "date_format": "%d-%m-%Y", "duplicate_policy": policy, "mode": mode,
        })
        return response

    def commit(self, *, replace=False):
        pending = self.client.session["pending_import"]
        data = {"action": "commit", "token": pending["token"]}
        if replace:
            data["confirm_replace"] = "on"
        return self.client.post("/imports/", data)

    @staticmethod
    def response_bytes(response):
        return b"".join(response.streaming_content) if response.streaming else response.content

    def report_link(self, response, source="preview"):
        links = re.findall(r'href="(/exports/rejected/[^"]*)"', response.content.decode())
        matching = [unescape(link) for link in links if f"source={source}" in link]
        self.assertEqual(len(matching), 1)
        return matching[0]

    def test_preview_commit_recommendations_sql_charts_and_exports(self):
        preview = self.preview()
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.context["preview"].summary["accepted_rows"], 4)
        self.assertEqual(preview.context["preview"].summary["rejected_rows"], 1)
        self.assertEqual(BasketItem.objects.count(), 0)
        self.assertIn("pending_import", self.client.session)
        rejected = self.client.get(self.report_link(preview))
        self.assertEqual(rejected.status_code, 200)
        self.assertIn(b"not-a-date", self.response_bytes(rejected))
        response = self.commit()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 4)
        self.assertEqual(ImportBatch.objects.count(), 1)
        self.assertTrue(AuditEvent.objects.filter(action="dataset_imported", actor=self.operator).exists())
        records = self.client.get("/records/", {"item_description": "milk"})
        self.assertEqual(records.context["page_obj"].paginator.count, 3)
        analytics = self.client.get("/analytics/", {"item": "milk", "top_k": 5})
        self.assertEqual(analytics.status_code, 200)
        self.assertContains(analytics, "bread")
        query = self.client.get("/queries/", {"query_name": "item_frequency", "item_description": "milk", "limit": 200})
        self.assertEqual(query.status_code, 200)
        self.assertContains(query, "bread")
        chart = self.client.get("/charts/items.svg", {"item_description": "milk"})
        self.assertEqual(chart.status_code, 200)
        self.assertTrue(chart["Content-Type"].startswith("image/svg+xml"))
        self.assertIn(b"bread", chart.content)
        export = self.client.get("/exports/records/", {"item_description": "milk", "mode": "raw"})
        self.assertEqual(export.status_code, 200)
        exported = list(csv.DictReader(StringIO(self.response_bytes(export).decode("utf-8-sig"))))
        self.assertEqual(len(exported), 3)
        self.assertEqual(sum(row["itemDescription"] == "milk" for row in exported), 2)
        self.assertEqual(self.client.get("/exports/summary/").status_code, 200)

    def test_duplicate_append_is_refused_without_creating_rows_or_audit_success(self):
        self.preview()
        self.commit()
        self.preview()
        response = self.commit()
        self.assertIn(response.status_code, (200, 400, 409))
        self.assertEqual(BasketItem.objects.count(), 4)
        self.assertEqual(ImportBatch.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="dataset_imported").count(), 1)

    def test_explicit_duplicate_policy_changes_retained_observations(self):
        preview = self.preview(policy="drop_exact")
        self.assertEqual(preview.context["preview"].summary["duplicates_removed"], 1)
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 3)
        self.assertEqual(ImportBatch.objects.get().duplicate_policy, "drop_exact")

    def test_replace_requires_confirmation_and_retains_accounts_and_audit(self):
        old = BasketRepository().add(BasketRecord("old", date(2010, 1, 1), "old item"))
        AuditEvent.objects.create(actor=self.operator, action="historic", object_id=str(old.record_id))
        self.preview(mode="replace")
        denied = self.commit()
        self.assertIn(denied.status_code, (200, 400))
        self.assertEqual(BasketItem.objects.count(), 1)
        self.assertEqual(self.commit(replace=True).status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 4)
        self.assertTrue(get_user_model().objects.filter(pk=self.operator.pk).exists())
        self.assertTrue(AuditEvent.objects.filter(action="historic").exists())

    def test_replace_refuses_a_first_confirmation_after_an_intervening_write(self):
        repository = BasketRepository()
        repository.add(BasketRecord("old", date(2010, 1, 1), "original"))
        self.preview(mode="replace")
        repository.add(BasketRecord("new", date(2010, 1, 2), "intervening"))
        response = self.commit(replace=True)
        self.assertContains(response, "dataset has changed", status_code=409)
        self.assertCountEqual(
            BasketItem.objects.values_list("item__name", flat=True), ["original", "intervening"]
        )
        self.assertFalse(ImportOperation.objects.exists())
        self.assertFalse(ImportBatch.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(action="dataset_imported").exists())
        self.assertFalse(list((self.storage / "raw").iterdir()))
        self.preview(mode="replace")
        self.assertEqual(self.commit(replace=True).status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 4)

    def test_unversioned_replace_refused_but_append_keeps_intervening_edits(self):
        self.preview(mode="replace")
        session = self.client.session
        session["pending_import"].pop("dataset_revision")
        session.save()
        self.assertEqual(self.commit(replace=True).status_code, 409)
        self.assertFalse(ImportOperation.objects.exists())
        self.preview()
        BasketRepository().add(BasketRecord("new", date(2010, 1, 2), "intervening"))
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 5)
        self.assertTrue(BasketItem.objects.filter(item__name="intervening").exists())

    def test_missing_invalid_and_other_sessions_commit_tokens_never_import(self):
        self.assertIn(self.client.post("/imports/", {"action": "commit", "token": "forged"}).status_code, (400, 409))
        self.preview()
        token = self.client.session["pending_import"]["token"]
        self.assertIn(self.client.post("/imports/", {"action": "commit", "token": "0" * len(token)}).status_code, (400, 409))
        other_browser = Client()
        other_browser.force_login(self.operator)
        self.assertIn(other_browser.post("/imports/", {"action": "commit", "token": token}).status_code, (400, 409))
        self.assertFalse(BasketItem.objects.exists())

    def test_non_ascii_confirmation_token_is_rejected_without_server_error(self):
        self.preview()
        response = self.client.post("/imports/", {"action": "commit", "token": "\u975eASCII-token"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BasketItem.objects.exists())

    def test_last_rejection_report_is_not_replaced_by_an_uncommitted_preview(self):
        self.preview()
        self.commit()
        new_file = self.CSV.replace(b"not-a-date", b"another-invalid-date")
        page = self.preview(new_file)
        previous = self.client.get(self.report_link(page, "last"))
        current = self.client.get(self.report_link(page))
        self.assertEqual(previous.status_code, 200)
        self.assertEqual(current.status_code, 200)
        self.assertIn(b"not-a-date", self.response_bytes(previous))
        self.assertNotIn(b"another-invalid-date", self.response_bytes(previous))
        self.assertIn(b"another-invalid-date", self.response_bytes(current))

    def test_report_links_never_follow_a_different_preview_or_completed_import(self):
        first = self.report_link(self.preview())
        token = self.client.session["pending_import"]["token"]
        self.assertNotIn(token, first)
        other = Client()
        other.force_login(self.operator)
        self.assertEqual(other.get(first).status_code, 400)
        self.assertEqual(self.client.get("/exports/rejected/").status_code, 400)
        self.assertEqual(self.client.get(first + "&report=duplicate").status_code, 400)
        second = self.report_link(self.preview(self.CSV.replace(b"not-a-date", b"bad-date")))
        self.assertNotEqual(first, second)
        self.assertContains(self.client.get(first), "link has expired", status_code=400)
        self.assertContains(self.client.get(second), "bad-date")
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(self.client.get(second).status_code, 400)
        old = self.report_link(self.client.get("/imports/"), "last")
        self.assertContains(self.client.get(old), "bad-date")
        self.preview()
        self.assertEqual(self.commit().status_code, 302)
        self.assertContains(self.client.get(old), "link has expired", status_code=400)
        current = self.report_link(self.client.get("/imports/"), "last")
        self.assertContains(self.client.get(current), "not-a-date")

    def test_invalid_and_empty_files_never_change_database(self):
        for content in (b"", b"wrong,headers\n1,2\n", b"Member_number,Date,itemDescription\n1001,broken,milk\n"):
            response = self.preview(content)
            self.assertIn(response.status_code, (200, 400))
            self.assertFalse(BasketItem.objects.exists())
            self.assertFalse(ImportBatch.objects.exists())

    def test_upload_basename_cannot_choose_storage_paths(self):
        response = self.preview(name="../../outside.csv")
        self.assertEqual(response.status_code, 200)
        pending = self.client.session["pending_import"]
        self.assertNotIn("..", pending.get("file_name", ""))
        self.assertFalse((self.storage.parent / "outside.csv").exists())
        self.assertTrue(any((self.storage / "staging").iterdir()))

    def test_crud_refreshes_analysis_and_stale_edit_does_not_overwrite(self):
        self.preview()
        self.commit()
        before = self.client.get("/charts/items.svg").content
        row = BasketItem.objects.filter(item__name="eggs").get()
        data = {"member_number": "2002", "transaction_date": "2015-01-02", "item_description": "new item", "version": 1}
        self.assertEqual(self.client.post(f"/records/{row.pk}/edit/", data).status_code, 302)
        stale = self.client.post(f"/records/{row.pk}/edit/", {**data, "item_description": "stale item"})
        self.assertIn(stale.status_code, (200, 409))
        row.refresh_from_db()
        self.assertEqual(row.version, 2)
        self.assertEqual(row.item.name, "new item")
        after = self.client.get("/charts/items.svg").content
        self.assertNotEqual(before, after)
        self.assertIn(b"new item", after)
        self.assertEqual(self.client.post(f"/records/{row.pk}/delete/", {"version": 2}).status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 3)
        self.assertEqual(AuditEvent.objects.filter(action="record_updated").count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="record_deleted").count(), 1)

    def test_export_mode_is_explicit_and_protects_spreadsheet_formula_cells(self):
        BasketRepository().add(BasketRecord("=1+1", date(2015, 1, 1), "+formula"))
        raw = self.client.get("/exports/records/", {"mode": "raw"})
        safe = self.client.get("/exports/records/", {"mode": "spreadsheet"})
        self.assertEqual(raw.status_code, 200)
        self.assertEqual(safe.status_code, 200)
        raw_row = list(csv.DictReader(StringIO(self.response_bytes(raw).decode("utf-8-sig"))))[0]
        safe_row = list(csv.DictReader(StringIO(self.response_bytes(safe).decode("utf-8-sig"))))[0]
        self.assertEqual(raw_row["Member_number"], "=1+1")
        self.assertEqual(safe_row["Member_number"], "'=1+1")
        self.assertEqual(safe_row["itemDescription"], "'+formula")
        self.assertEqual(self.client.get("/exports/records/", {"mode": "unknown"}).status_code, 400)

