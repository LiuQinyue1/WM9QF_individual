"""Meaningful tests of data boundaries and cleaning/export semantics."""

import csv
import hashlib
import io
import unittest
from datetime import date, datetime

from backend.domain import BasketRecord
from backend.exceptions import ResourceLimitError, ValidationError
from data_processing.cleaner import DataCleaner
from data_processing.exporter import ReportExporter
from data_processing.loader import DataLoader
from data_processing.validators import validate_date, validate_item, validate_member

HEADER = "Member_number,Date,itemDescription\n"


def dataset(lines: str):
    return DataLoader().load((HEADER + lines).encode("utf-8"))


class LoaderTests(unittest.TestCase):
    def test_header_alias_order_bom_hash_and_identifier(self):
        content = "\ufeffitemDescription,Member number,Date\r\nMilk,0007,02-01-2026\r\n".encode("utf-8")
        result = DataLoader().load(io.BytesIO(content))
        self.assertEqual(result.source_hash, hashlib.sha256(content).hexdigest())
        self.assertEqual(result.rows[0]["member_number"], "0007")
        self.assertEqual(result.rows[0]["source_row"], "2")

    def test_missing_extra_duplicate_or_conflicting_columns_fail(self):
        headers = [
            "Member_number,Date",
            "Member_number,Date,itemDescription,extra",
            "Member_number,Date,Date",
            "Member_number,Member number,Date",
            "Member_number,Date,item_description",
        ]
        for header in headers:
            with self.subTest(header=header), self.assertRaises(ValidationError):
                DataLoader().load((header + "\n1,01-01-2026,milk\n").encode())

    def test_malformed_count_quote_encoding_nul_and_empty_fail(self):
        values = [
            b"", b" \n", HEADER.encode(),
            (HEADER + "1,01-01-2026\n").encode(),
            (HEADER + '1,01-01-2026,"unclosed\n').encode(),
            HEADER.encode() + b"1,01-01-2026,\xff\n",
            HEADER.encode() + b"1,01-01-2026,mi\x00lk\n",
        ]
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                DataLoader().load(value)

    def test_byte_row_and_field_limits(self):
        content = (HEADER + "1,01-01-2026,milk\n2,01-01-2026,bread\n").encode()
        with self.assertRaises(ResourceLimitError):
            DataLoader(max_bytes=len(content) - 1).load(content)
        with self.assertRaises(ResourceLimitError):
            DataLoader(max_rows=1).load(content)
        with self.assertRaises(ResourceLimitError):
            DataLoader(max_field_length=9).load(content)
        self.assertEqual(len(DataLoader(max_bytes=len(content), max_rows=2).load(content).rows), 2)

    def test_multiline_record_tracks_starting_line(self):
        result = dataset('1,01-01-2026,"milk\ncream"\n2,02-01-2026,bread\n')
        self.assertEqual([row["source_row"] for row in result.rows], ["2", "4"])


class CleanerTests(unittest.TestCase):
    def test_normalisation_duplicates_and_input_immutability(self):
        raw = dataset("0001,01-01-2026,  MILK  \n0001,01-01-2026,ｍｉｌｋ\n0002,02-01-2026,Whole   Bread\n")
        original = [row.copy() for row in raw.rows]
        preserved = DataCleaner().clean(raw)
        deduped = DataCleaner(duplicate_policy="drop_exact").clean(raw)
        self.assertEqual(raw.rows, original)
        self.assertEqual([r.item_description for r in preserved.records], ["milk", "milk", "whole bread"])
        self.assertEqual(preserved.records[0].member_number, "0001")
        self.assertEqual(preserved.summary["duplicate_candidates"], 2)
        self.assertEqual(preserved.summary["normalised_item_rows"], 3)
        self.assertEqual(len(deduped.records), 2)
        self.assertEqual(deduped.summary["duplicates_removed"], 1)
        self.assertEqual(deduped.records[0].source_row, 2)

    def test_rejections_retain_raw_values_and_reasons(self):
        raw = dataset(" ,01-01-2026,milk\n002,31-02-2026,bread\n003,02-01-2026, \n004,03-01-2026,tea\n")
        result = DataCleaner().clean(raw)
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.summary["rejected_rows"], 3)
        self.assertEqual(result.rejected[0]["member_number"], " ")
        self.assertIn("required", result.rejected[0]["reason"])
        self.assertEqual(result.rejected[1]["transaction_date"], "31-02-2026")

    def test_dates_are_explicit_and_relations_are_preserved(self):
        raw = dataset("009,03-01-2026,tea\n001,02-01-2026,bread\n")
        result = DataCleaner().clean(raw)
        self.assertEqual(
            [(r.member_number, r.transaction_date, r.item_description) for r in result.records],
            [("009", date(2026, 1, 3), "tea"), ("001", date(2026, 1, 2), "bread")],
        )
        iso = dataset("001,2026-01-02,milk\n")
        self.assertEqual(len(DataCleaner().clean(iso).rejected), 1)
        self.assertEqual(DataCleaner(date_format="%Y-%m-%d").clean(iso).records[0].transaction_date, date(2026, 1, 2))

    def test_legacy_rejection_report_keeps_sql_like_text_but_new_csv_rejects_invalid_id(self):
        raw = dataset("' OR 1=1 --,01-01-2026,<script>alert(1)</script>\n002,02-01-2026,mil\tk\n")
        current = DataCleaner().clean(raw)
        self.assertEqual(current.records, [])
        self.assertIn("Member number", current.rejected[0]["reason"])
        self.assertIn("control", current.rejected[1]["reason"])
        result = DataCleaner(rule_version=DataCleaner.LEGACY_VERSION).clean(raw)
        self.assertEqual(result.records[0].member_number, "' OR 1=1 --")
        self.assertEqual(result.records[0].item_description, "<script>alert(1)</script>")
        self.assertEqual(len(result.rejected), 1)

    def test_count_identity_and_all_rejected_case(self):
        result = DataCleaner(duplicate_policy="drop_exact").clean(dataset(
            "1,01-01-2026,milk\n1,01-01-2026,milk\n,01-01-2026,bread\n"
        ))
        counts = result.summary
        self.assertEqual(counts["input_rows"], counts["accepted_rows"] + counts["rejected_rows"] + counts["duplicates_removed"])
        self.assertEqual(DataCleaner().clean(dataset(",01-01-2026,milk\n")).records, [])

    def test_shared_validators_enforce_boundaries(self):
        self.assertEqual(validate_member(" 0001 "), "0001")
        self.assertEqual(validate_item("  WHOLE   Milk "), "whole milk")
        self.assertEqual(validate_date(date(2026, 1, 2)), date(2026, 1, 2))
        invalid_calls = [
            lambda: validate_member("x" * 65),
            lambda: validate_item("x" * 201),
            lambda: validate_member(123),
            lambda: validate_item("\u200bmilk"),
            lambda: validate_date(datetime(2026, 1, 1)),
            lambda: DataCleaner(duplicate_policy="guess"),
            lambda: DataCleaner(date_format="auto"),
        ]
        for call in invalid_calls:
            with self.subTest(call=call), self.assertRaises(ValidationError):
                call()


class ExporterTests(unittest.TestCase):
    def setUp(self):
        self.exporter = ReportExporter()

    @staticmethod
    def parse(content):
        return list(csv.reader(io.StringIO(content.decode("utf-8-sig"), newline="")))

    def test_machine_roundtrip_keeps_values_and_uses_iso(self):
        records = [BasketRecord("0001", date(2026, 1, 2), 'milk, "whole"')]
        output = self.exporter.records_csv(records, spreadsheet_safe=False)
        self.assertTrue(output.startswith(b"\xef\xbb\xbf"))
        result = DataCleaner(date_format="%Y-%m-%d").clean(DataLoader().load(output))
        self.assertEqual(result.records[0].member_number, records[0].member_number)
        self.assertEqual(result.records[0].item_description, records[0].item_description)
        self.assertEqual(result.records[0].transaction_date, records[0].transaction_date)

    def test_formula_protection_and_raw_export_are_distinct(self):
        dangerous = ["=1+2", "+1", "-1", "@SUM(1)", "  =1", "＝1+2", "\t=1"]
        records = [BasketRecord("0001", date(2026, 1, 2), value) for value in dangerous]
        safe = self.parse(self.exporter.records_csv(records))
        raw = self.parse(self.exporter.records_csv(records, spreadsheet_safe=False))
        self.assertEqual([row[2] for row in safe[1:]], ["'" + value for value in dangerous])
        self.assertEqual([row[2] for row in raw[1:]], dangerous)
        self.assertEqual([record.item_description for record in records], dangerous)

    def test_rejected_and_summary_content(self):
        rejected = [{"source_row": 2, "member_number": "", "transaction_date": "bad", "item_description": "=1", "reason": "Invalid date"}]
        rows = self.parse(self.exporter.rejected_csv(rejected))
        self.assertEqual(rows[1], ["2", "", "bad", "'=1", "Invalid date"])
        summary = self.parse(self.exporter.summary_csv({"records": 0, "difference": -2, "label": "=1"}))
        self.assertEqual(summary[2], ["difference", "-2"])
        self.assertEqual(summary[3], ["label", "'=1"])

    def test_empty_exports_keep_headers(self):
        self.assertEqual(len(self.parse(self.exporter.records_csv([]))), 1)
        self.assertEqual(len(self.parse(self.exporter.rejected_csv([]))), 1)


if __name__ == "__main__":
    unittest.main()
