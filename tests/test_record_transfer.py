"""Exercise real raw downloads, transfer limits and pagination beyond 10,000 pages."""

from datetime import date
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from backend.bootstrap import import_service
from backend.config import CONFIG
from backend.domain import BasketRecord
from backend.exceptions import ResourceLimitError
from data_processing.exporter import ReportExporter
from database.basket_repository import BasketRepository
from database.models import BasketItem, ImportBatch


class RecordTransferTests(TestCase):
    row = BasketRecord("001", date(2026, 3, 9), 'caf\u00e9 "dark", milk')

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client.force_login(get_user_model().objects.create_superuser("transfer-check"))
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name) / "basket-records.csv"
        self.raw = ReportExporter().records_csv([self.row] * 2, spreadsheet_safe=False)
        self.source.write_bytes(self.raw)

    def load(self, *args):
        output = StringIO()
        call_command("load_dataset", str(self.source), *args, stdout=output)
        return output.getvalue()

    def test_exact_web_limits_and_warnings_include_all_pages_and_encoded_bytes(self):
        for _ in range(2):
            BasketRepository().add(self.row)
        with patch.dict(CONFIG["limits"], page_size=1, import_rows=2, upload_bytes=len(self.raw)):
            self.assertNotContains(self.client.get("/records/"), "--transfer")
            for change in ({"import_rows": 1}, {"upload_bytes": len(self.raw) - 1}):
                with self.subTest(change=change), patch.dict(CONFIG["limits"], change):
                    self.assertContains(self.client.get("/records/"), "--transfer")
                    empty = self.client.get("/records/?member_number=999")
                    self.assertNotContains(empty, "--transfer")
                    download = self.client.get("/exports/records/?mode=raw")
                    self.assertEqual(download.content, self.raw)

    def test_local_transfer_preserves_duplicates_beyond_web_limits(self):
        with patch.dict(CONFIG["limits"], import_rows=1, upload_bytes=len(self.raw) - 1):
            with self.assertRaisesRegex(CommandError, "upload limit"):
                self.load("--date-format", "iso")
            self.assertIn("Dry run", self.load("--transfer", "--dry-run"))
            self.assertFalse(BasketItem.objects.exists())
            self.assertIn("records=2", self.load("--transfer"))
            self.assertIn("Already imported", self.load("--transfer"))
            self.assertEqual(ImportBatch.objects.count(), 1)
            self.assertEqual(self.client.get("/exports/records/?mode=raw").content, self.raw)
            with self.assertRaises(ResourceLimitError):
                import_service().preview(self.raw, "%Y-%m-%d", "preserve")
        with patch.dict(CONFIG["limits"], import_rows=1):
            with self.assertRaisesRegex(ResourceLimitError, "1-record limit"):
                import_service().preview(self.raw, "%Y-%m-%d", "preserve")

    def test_transfer_rejects_incompatible_flags_and_retains_hard_bounds(self):
        for args in (("--append",), ("--duplicate-policy", "drop_exact"), ("--date-format", "dmy")):
            with self.subTest(args=args), self.assertRaisesRegex(CommandError, "--transfer"):
                self.load("--transfer", *args)
        with patch.dict(CONFIG["limits"], analysis_rows=1):
            with self.assertRaisesRegex(CommandError, "1-record limit"):
                self.load("--transfer")
            self.source.write_bytes(b"x" * 2049)
            with self.assertRaisesRegex(CommandError, "2048-byte"):
                self.load("--transfer")
        self.assertFalse(BasketItem.objects.exists())
        self.assertFalse(ImportBatch.objects.exists())

    @patch.dict(CONFIG["limits"], page_size=1)
    def test_last_page_remains_accessible_beyond_ten_thousand(self):
        BasketRepository().add(self.row)
        first = BasketItem.objects.get()
        BasketItem.objects.bulk_create(
            [
                BasketItem(transaction_id=first.transaction_id, item_id=first.item_id)
                for _ in range(10_000)
            ]
        )
        self.assertContains(self.client.get("/records/"), "page=10001#records-title")
        self.assertContains(self.client.get("/records/?page=10001"), "Page 10001 of 10001")
        self.assertEqual(self.client.get("/records/?page=10002").status_code, 404)
