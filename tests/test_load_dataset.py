"""Exercise the offline dataset loader through Django's management interface."""

from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import DatabaseError
from django.test import TestCase

from database.models import AuditEvent, BasketItem, DatasetRevision, ImportBatch


class LoadDatasetTests(TestCase):
    HEADER = b"Member_number,Date,itemDescription\n"
    DATA = HEADER + b"001,01-02-2015,Whole Milk\n001,01-02-2015,bread\n"

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "basket records.csv"
        self.source.write_bytes(self.DATA)

    def load(self, *args):
        output = StringIO()
        call_command("load_dataset", str(self.source), *args, stdout=output)
        return output.getvalue()

    @staticmethod
    def state():
        return (
            BasketItem.objects.count(), ImportBatch.objects.count(), AuditEvent.objects.count(),
            DatasetRevision.objects.values_list("token", flat=True).first(),
        )

    def test_offline_import_normalises_values_and_repeating_it_is_a_no_op(self):
        self.assertIn("records=2 baskets=1 members=1 items=2", self.load())
        self.assertFalse(get_user_model().objects.exists())
        self.assertIsNone(ImportBatch.objects.get().actor)
        self.assertEqual(ImportBatch.objects.get().source_name, self.source.name)
        self.assertEqual(AuditEvent.objects.get().action, "dataset_imported")
        row = BasketItem.objects.get(item__name="whole milk")
        self.assertEqual(row.transaction.member_id, "001")
        self.assertEqual(row.transaction.date.isoformat(), "2015-02-01")
        self.assertEqual(self.source.read_bytes(), self.DATA)
        loaded = self.state()
        self.assertIsNotNone(loaded[-1])
        self.source = self.source.rename(self.source.with_name("same.csv"))
        self.assertIn("Already imported", self.load())
        self.assertIn("Already imported", self.load("--append"))
        with self.assertRaisesRegex(CommandError, "different settings"):
            self.load("--append", "--duplicate-policy", "drop_exact")
        self.assertEqual(self.state(), loaded)

    def test_dry_run_and_explicit_cleaning_options(self):
        self.source.write_bytes(self.HEADER + b"1,2014-12-03,milk\n" * 2)
        before = self.state()
        args = ("--date-format", "iso", "--duplicate-policy", "drop_exact")
        self.assertIn("Dry run", self.load("--dry-run", *args))
        self.assertEqual(self.state(), before)
        self.assertIn("duplicates_removed=1", self.load(*args))
        self.assertEqual(BasketItem.objects.count(), 1)

    def test_distinct_input_needs_explicit_append(self):
        self.load()
        before = self.state()
        self.source.write_bytes(self.HEADER + b"2,05-04-2014,curd\n")
        with self.assertRaisesRegex(CommandError, "--append"):
            self.load()
        self.assertEqual(self.state(), before)
        self.load("--append")
        self.assertEqual(self.state()[:3], (3, 2, 2))
        self.assertNotEqual(self.state()[-1], before[-1])

    def test_rejected_rows_cancel_the_entire_import_and_report_source_line(self):
        self.source.write_bytes(self.DATA + b"001,31-02-2015,tea\n")
        before = self.state()
        for args in ((), ("--dry-run",)):
            with self.subTest(args=args), self.assertRaisesRegex(CommandError, "line 4"):
                self.load(*args)
            self.assertEqual(self.state(), before)

    def test_incorrect_header_bad_encoding_and_malformed_rows_are_not_persisted(self):
        before = self.state()
        for content in (
            self.DATA.replace(b"itemDescription", b"itemDescripton"),
            self.DATA + b"001,01-02-2015,\xff\n",
            self.DATA + b'001,01-02-2015,"unterminated\n',
        ):
            with self.subTest(content=content), self.assertRaises(CommandError):
                self.source.write_bytes(content)
                self.load()
            self.assertEqual(self.state(), before)

    def test_missing_and_oversized_sources_are_rejected_before_parsing(self):
        with patch("database.management.commands.load_dataset.limit", return_value=8):
            with self.assertRaisesRegex(CommandError, "upload limit"):
                self.load()
        self.source = self.source.with_name("absent.csv")
        with self.assertRaisesRegex(CommandError, "readable CSV"):
            self.load()

    def test_failed_audit_rolls_back_an_append_and_preserves_existing_data(self):
        self.load()
        before = self.state()
        self.source.write_bytes(self.HEADER + b"2,05-04-2014,curd\n")
        with patch("backend.services.import_service.record_activity", side_effect=DatabaseError):
            with self.assertRaisesRegex(CommandError, "Database unavailable"):
                self.load("--append")
        self.assertEqual(self.state(), before)
