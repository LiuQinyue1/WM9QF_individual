"""CSV v2 tests, including preview, confirmation, rejection export and upgrade."""

import csv
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase as UnitTest

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from backend.exceptions import ValidationError
from data_processing.cleaner import DataCleaner
from data_processing.loader import DataLoader
from database.models import BasketItem, ImportBatch

HEADER = "Member_number,Date,itemDescription\r\n"
MIXED = (
    HEADER
    + '0001,29-02-2024,"Milk, ""whole"""\r\n'
    + "A-02,29-02-2024,牛奶\r\n"
    + "NULL,31-02-2026,N/A\r\n"
    + "0003,1-2-2026,apples\r\n"
    + "0004,01-02-2026,＝1+2\r\n"
    + "AB 12,01-02-2026,salt\r\n"
)


def cleaned(rows, fmt="%d-%m-%Y"):
    return DataCleaner(fmt).clean(DataLoader().load((HEADER + rows).encode("utf-8-sig")))


class CsvValueTests(UnitTest):
    def test_valid_items_preserve_symbols_and_do_not_merge_ids(self):
        names = ["UHT-milk", "rolls/buns", "liquor (appetizer)", "Cheddar 20%", "牛奶", "Kids' Tea"]
        rows = "".join(f"A_{i:02d},2024-02-29,{item}\n" for i, item in enumerate(names))
        result = cleaned(rows + "0001,2024-02-29,NaCl\n1,2024-02-29,NaCl\n", "%Y-%m-%d")
        self.assertFalse(result.rejected)
        self.assertEqual([r.item_description for r in result.records[:-2]], [s.casefold() for s in names])
        self.assertEqual([r.member_number for r in result.records[-2:]], ["0001", "1"])

    def test_invalid_values_are_reported_separately_without_silent_editing(self):
        result = DataCleaner().clean(DataLoader().load(MIXED.encode()))
        self.assertEqual([r.source_row for r in result.records], [2, 3])
        self.assertEqual(result.records[0].item_description, 'milk, "whole"')
        self.assertEqual([r["source_row"] for r in result.rejected], [4, 5, 6, 7])
        bad = result.rejected[0]
        self.assertEqual(bad["member_number"], "NULL")
        self.assertEqual(bad["item_description"], "N/A")
        self.assertEqual(bad["reason"].count("missing-value marker"), 2)
        self.assertIn("valid calendar date", bad["reason"])
        self.assertIn("DD-MM-YYYY", result.rejected[1]["reason"])
        self.assertIn("start", result.rejected[2]["reason"])
        self.assertIn("Member number", result.rejected[3]["reason"])

    def test_exact_markers_not_substrings_and_leading_formula_prefixes(self):
        invalid = [" n/a ", "ＮｕＬＬ", "NaN", "#N/A", "Tea\ufffd", "A\u2028B", "!!",
                   "  +sum", "＠total", "-2", "=1", "a" * 201]
        valid = ["banana", "null island", "N/A brand", "vitamin A+B", "a" * 200]
        result = cleaned("".join(f"0001,01-12-2026,{item}\n" for item in invalid + valid))
        self.assertEqual(len(result.rejected), len(invalid))
        self.assertEqual([r.item_description for r in result.records], [s.casefold() for s in valid])

    def test_id_syntax_and_dates_include_boundary_cases(self):
        ids = ["-1", "=A1", "1.0", "a" * 65, "NAN", "a" * 64, "x-7_2"]
        result = cleaned("".join(f"{s},01-01-2020,tea\n" for s in ids))
        self.assertEqual([r.member_number for r in result.records], ids[-2:])
        days = ["2023-02-29", "2024-2-29", "2024-02-29 00:00", "2024-02-29"]
        result = cleaned("".join(f"1,{s},tea\n" for s in days), "%Y-%m-%d")
        self.assertEqual([r.transaction_date.isoformat() for r in result.records], [days[-1]])

    def test_an_unquoted_comma_still_stops_the_file(self):
        with self.assertRaisesRegex(ValidationError, "line 3"):
            cleaned("001,01-01-2015,tea\n002,01-01-2015,apples, sliced\n")


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class CsvContractWorkflowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        settings = override_settings(STORAGE_DIR=self.root)
        settings.enable()
        self.addCleanup(settings.disable)
        self.client.force_login(get_user_model().objects.create_superuser("csv-test"))

    def preview(self, text):
        return self.client.post("/imports/", {
            "action": "preview", "file": SimpleUploadedFile("input.csv", text.encode()),
            "mode": "append", "duplicate_policy": "preserve", "date_format": "%d-%m-%Y",
        })

    def confirm(self):
        return self.client.post("/imports/", {
            "action": "commit", "token": self.client.session["pending_import"]["token"],
        })

    def test_rejections_exported_and_only_accepted_records_committed(self):
        response = self.preview(MIXED)
        self.assertContains(response, "4 rejected")
        self.assertContains(response, "basket-template.csv")
        self.assertFalse(BasketItem.objects.exists())
        report_id = self.client.session["pending_import"]["report_id"]
        rejected = self.client.get("/exports/rejected/", {"report": report_id})
        rows = list(csv.DictReader(StringIO(rejected.content.decode("utf-8-sig"))))
        self.assertEqual([r["source_row"] for r in rows], ["4", "5", "6", "7"])
        self.assertEqual(rows[2]["item_description"], "'＝1+2")
        self.assertEqual(self.confirm().status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 2)
        self.assertEqual(ImportBatch.objects.get().summary["rule_version"], DataCleaner.RULE_VERSION)
        report = self.client.get("/exports/rejected/", {"source": "last", "report": report_id})
        self.assertEqual(report.content, rejected.content)

    def test_all_invalid_has_no_confirmation_and_cannot_be_forced(self):
        response = self.preview(HEADER + "NULL,31-02-2020,N/A\n")
        self.assertContains(response, "There are no accepted records")
        self.assertNotContains(response, 'value="commit"')
        self.assertEqual(self.confirm().status_code, 400)
        self.assertFalse(ImportBatch.objects.exists())
        self.assertFalse(BasketItem.objects.exists())

    def test_legacy_preview_needs_refresh_but_completed_report_still_uses_its_rules(self):
        self.preview(HEADER + "001,1-2-2026,tea\n")
        session = self.client.session
        data = session["pending_import"].copy()
        data.pop("rule_version")
        session["pending_import"] = data
        session.save()
        self.assertContains(self.confirm(), "rules have changed", status_code=400)
        self.assertFalse(BasketItem.objects.exists())
        (self.root / "raw").mkdir(exist_ok=True)
        name = data["token"] + ".csv"
        (self.root / "staging" / name).rename(self.root / "raw" / name)
        session = self.client.session
        session["last_import"] = data
        session.save()
        report = self.client.get("/exports/rejected/", {"source": "last", "report": data["report_id"]})
        self.assertEqual(report.status_code, 200)
        self.assertEqual(len(list(csv.reader(StringIO(report.content.decode("utf-8-sig"))))), 1)

    def test_upgrade_does_not_allow_reappending_an_existing_v1_batch(self):
        text = HEADER + "0001,01-02-2026,tea\n"
        source = sha256(text.encode()).hexdigest()
        key = sha256(f"{source}|%d-%m-%Y|preserve|basket-cleaning-v1".encode()).hexdigest()
        ImportBatch.objects.create(
            fingerprint=key, source_name="old.csv", source_hash=source, duplicate_policy="preserve",
            date_format="%d-%m-%Y", summary={"rule_version": "basket-cleaning-v1"},
        )
        self.preview(text)
        self.assertContains(self.confirm(), "already imported", status_code=400)
        self.assertEqual(ImportBatch.objects.count(), 1)
        self.assertFalse(BasketItem.objects.exists())

