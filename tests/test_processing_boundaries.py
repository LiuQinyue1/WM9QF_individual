"""Boundary and failure cases for CSV ingestion, cleaning and export."""

import csv
import unittest
from datetime import date
from hashlib import sha256
from io import BytesIO, StringIO
from unittest.mock import Mock

from backend.domain import RawDataset
from backend.exceptions import ResourceLimitError, ValidationError
from data_processing.cleaner import DataCleaner
from data_processing.exporter import ReportExporter
from data_processing.loader import DataLoader
from data_processing.validators import (
    validate_csv_date,
    validate_csv_item,
    validate_csv_member,
    validate_date,
)

HEADER = b"Member_number,Date,itemDescription\n"
FIRST_CHUNK = HEADER + b"01,01-01-2026,tea\n"
TWO_ROWS = FIRST_CHUNK + b"02,02-01-2026,coffee\n"


class ShortReadStream(BytesIO):
    """Simulate a binary source that has only one chunk ready per read."""

    def read(self, size=-1):
        chunk_size = len(FIRST_CHUNK)
        return super().read(chunk_size if size < 0 else min(size, chunk_size))


class LoaderBoundaryTests(unittest.TestCase):
    def test_path_text_and_decoded_stream_are_not_treated_as_bytes(self):
        for source in ("input.csv", TWO_ROWS.decode(), StringIO(TWO_ROWS.decode())):
            with self.subTest(source=type(source).__name__), self.assertRaisesRegex(
                ValidationError, "binary file stream"
            ):
                DataLoader().load(source)

    def test_short_read_at_a_record_boundary_is_not_eof(self):
        raw = DataLoader(max_bytes=len(TWO_ROWS)).load(ShortReadStream(TWO_ROWS))
        self.assertEqual([row["member_number"] for row in raw.rows], ["01", "02"])
        self.assertEqual(raw.source_hash, sha256(TWO_ROWS).hexdigest())

    def test_short_reads_still_enforce_the_cumulative_byte_limit(self):
        stream = ShortReadStream(TWO_ROWS)
        with self.assertRaisesRegex(ResourceLimitError, "byte upload limit"):
            DataLoader(max_bytes=len(TWO_ROWS) - 1).load(stream)
        self.assertEqual(stream.tell(), len(TWO_ROWS))

    def test_later_read_failure_cannot_publish_a_partial_dataset(self):
        for failure in (None, "unexpected text", OSError("read interrupted")):
            with self.subTest(failure=failure):
                stream = Mock(spec=BytesIO)
                stream.read.side_effect = [FIRST_CHUNK, failure]
                with self.assertRaises(ValidationError) as caught:
                    DataLoader().load(stream)
                if isinstance(failure, OSError):
                    self.assertIs(caught.exception.__cause__, failure)
                else:
                    self.assertIn("binary", str(caught.exception))

    def test_one_row_limit_counts_records_and_reads_only_one_extra_byte(self):
        data = HEADER + b'1,01-01-2026,"tea\nleaves"\n'
        loader = DataLoader(max_rows=1, max_bytes=len(data))
        self.assertEqual(loader.load(BytesIO(data)).rows[0]["item_description"], "tea\nleaves")
        stream = BytesIO(data + b"2,01-01-2026,bread\n")
        with self.assertRaisesRegex(ResourceLimitError, "byte upload limit"):
            loader.load(stream)
        self.assertEqual(stream.tell(), len(data) + 1)

    def test_invalid_limit_types_are_rejected_even_when_equal_to_one(self):
        for name in ("max_rows", "max_bytes", "max_field_length"):
            for value in (True, 1.0, 0):
                with self.subTest(option=name, value=value), self.assertRaisesRegex(
                    ValidationError, name
                ):
                    DataLoader(**{name: value})


class ValidationBoundaryTests(unittest.TestCase):
    def test_shared_date_validator_never_guesses_or_repairs_dates(self):
        self.assertEqual(validate_date("03-04-2024"), date(2024, 4, 3))
        with self.assertRaisesRegex(ValidationError, "Choose"):
            validate_date("03-04-2024", "%m-%d-%Y")
        with self.assertRaisesRegex(ValidationError, "does not match") as caught:
            validate_date("31-04-2024")
        self.assertIsInstance(caught.exception.__cause__, ValueError)

    def test_case_folding_can_push_an_item_past_the_limit(self):
        # A single sharp s becomes two letters when the item is case-folded.
        for size in (199, 200, 201):
            with self.subTest(normalised_length=size):
                prefix = "a" * (size - 2)
                if size <= 200:
                    self.assertEqual(validate_csv_item(prefix + "ß"), prefix + "ss")
                else:
                    with self.assertRaisesRegex(ValidationError, "Normalised item"):
                        validate_csv_item(prefix + "ß")

    def test_collapsing_spaces_cannot_hide_an_oversized_raw_item(self):
        self.assertEqual(validate_csv_item("a" + " " * 198 + "b"), "a b")
        with self.assertRaisesRegex(ValidationError, "at most 200"):
            validate_csv_item("a" + " " * 199 + "b")

    def test_non_text_fields_are_not_coerced(self):
        for check, args in (
            (validate_csv_member, (12,)),
            (validate_csv_item, (None,)),
            (validate_csv_date, (date(2024, 2, 29), "%Y-%m-%d")),
        ):
            with self.subTest(field=check.__name__), self.assertRaisesRegex(
                ValidationError, "must be text"
            ):
                check(*args)

    def test_century_dates_and_ascii_date_layout(self):
        self.assertEqual(validate_csv_date("2000-02-29", "%Y-%m-%d"), date(2000, 2, 29))
        for text, fmt, reason in (
            ("1900-02-29", "%Y-%m-%d", "calendar date"),
            ("29-02-2100", "%d-%m-%Y", "calendar date"),
            ("２０００-02-29", "%Y-%m-%d", "must match"),
            ("02/29/2000", "%m/%d/%Y", "Choose"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValidationError, reason):
                validate_csv_date(text, fmt)


class CleaningEvidenceTests(unittest.TestCase):
    def test_unknown_rules_do_not_silently_reinterpret_a_saved_preview(self):
        with self.assertRaisesRegex(ValidationError, "Unknown CSV rules"):
            DataCleaner(rule_version="unrecognised")

    def test_bad_source_metadata_falls_back_for_accepted_and_rejected_rows(self):
        row = {"member_number": "01", "transaction_date": "01-01-2026", "item_description": "tea"}
        raw = RawDataset(
            rows=[dict(row, source_row="?"), dict(row, source_row="", member_number="")],
            source_hash="synthetic",
        )
        result = DataCleaner().clean(raw)
        self.assertEqual([record.source_row for record in result.records], [2])
        self.assertEqual([entry["source_row"] for entry in result.rejected], [3])
        self.assertIn("Member number", result.rejected[0]["reason"])

    def test_multiline_rejection_preserves_source_lines_after_deduplication(self):
        data = (
            HEADER
            + b'01,01-01-2026,"tea\r\nleaves"\r\n'
            + b"01,01-01-2026,TEA\r\n01,01-01-2026,tea\r\n"
            + b"01,02-01-2026,tea\r\n1,01-01-2026,tea\r\n"
        )
        result = DataCleaner(duplicate_policy="drop_exact").clean(DataLoader().load(data))
        self.assertEqual([record.source_row for record in result.records], [4, 6, 7])
        self.assertEqual(result.summary["duplicates_removed"], 1)
        report = ReportExporter().rejected_csv(result.rejected)
        rows = list(csv.DictReader(StringIO(report.decode("utf-8-sig"), newline="")))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_row"], "2")
        self.assertEqual(rows[0]["item_description"], "tea\r\nleaves")
        self.assertIn("control", rows[0]["reason"])


class MemberExportTests(unittest.TestCase):
    def test_control_prefix_is_protected_only_in_the_spreadsheet_view(self):
        exporter = ReportExporter()
        source = [{"member": "\u200bOld", "baskets": 2, "records": 7}]
        for safe, member in ((True, "'\u200bOld"), (False, "\u200bOld")):
            with self.subTest(spreadsheet_safe=safe):
                data = exporter.members_csv(iter(source), spreadsheet_safe=safe)
                self.assertEqual(
                    data.decode("utf-8-sig"),
                    f'"Member_number","baskets","records"\r\n"{member}","2","7"\r\n',
                )
