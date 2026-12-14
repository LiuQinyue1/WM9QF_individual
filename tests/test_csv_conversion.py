"""Offline conversion must preserve text and leave source and existing targets intact."""

import codecs
import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from backend.config import CONFIG
from backend.exceptions import ResourceLimitError, ValidationError
from data_processing.convert_csv import convert_csv, main

HEADER = "Member_number,Date,itemDescription\r\n"


class ConversionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "original file.csv"
        self.output = self.root / "copy.csv"

    def test_encodings_preserve_quotes_newlines_and_invalid_business_values(self):
        for encoding, item in (
            ("gbk", "牛奶"), ("gb18030", "牛奶🍎"), ("cp1252", "Café €"),
            ("utf-16-le", "牛奶"), ("utf-16-be", "牛奶"),
        ):
            with self.subTest(encoding=encoding):
                text = HEADER + f'0003,31-02-2026,"  {item}, ""A""  "\r\n'
                bom = {"utf-16-le": codecs.BOM_UTF16_LE, "utf-16-be": codecs.BOM_UTF16_BE}
                raw = bom.get(encoding, b"") + text.encode(encoding)
                self.source.write_bytes(raw)
                name = "utf-16" if encoding in bom else encoding
                self.assertEqual(convert_csv(self.source, self.output, name), 1)
                self.assertEqual(self.source.read_bytes(), raw)
                self.assertEqual(self.output.read_bytes(), codecs.BOM_UTF8 + text.encode())
                self.output.unlink()

    def test_bom_mismatch_bad_bytes_nul_and_bad_structure_leave_no_copy(self):
        good = HEADER + "0002,01-01-2026,Milk\r\n"
        for encoding, raw in (
            ("gb18030", good.encode("utf-8-sig")),
            ("cp1252", good.encode("utf-16")),
            ("utf-16", good.encode("utf-16-le")),
            ("utf-16", good.encode("utf-32")),
            ("gbk", good.encode() + b"\x81"),
            ("utf-16", good.replace("Milk", "M\0ilk").encode("utf-16")),
            ("cp1252", good.replace("Milk", "M\0ilk").encode()),
            ("cp1252", b"wrong,header\r\n1,2\r\n"),
            ("gbk", HEADER.encode() + b"1,2\r\n"),
        ):
            with self.subTest(encoding=encoding, prefix=raw[:4]):
                self.source.write_bytes(raw)
                with self.assertRaises(ValidationError):
                    convert_csv(self.source, self.output, encoding)
                self.assertEqual(self.source.read_bytes(), raw)
                self.assertFalse(self.output.exists())

    def test_rejects_oversize_source_converted_output_row_and_field(self):
        raw = (HEADER + "1,01-01-2026,Café\r\n" * 2).encode("cp1252")
        self.source.write_bytes(raw)
        for limits in (
            {"upload_bytes": len(raw) - 1}, {"upload_bytes": len(raw)},
            {"import_rows": 1}, {"field_length": 9},
        ):
            with self.subTest(limits=limits), patch.dict(CONFIG["limits"], limits):
                with self.assertRaises(ResourceLimitError):
                    convert_csv(self.source, self.output, "cp1252")
                self.assertFalse(self.output.exists())

    def test_existing_target_and_source_are_never_overwritten(self):
        raw = (HEADER + "1,01-01-2026,Milk\r\n").encode()
        self.source.write_bytes(raw)
        self.output.write_bytes(b"original target")
        for target in (self.source, self.output):
            with self.assertRaisesRegex(ValidationError, "already exists"):
                convert_csv(self.source, target, "gbk")
        self.assertEqual(self.source.read_bytes(), raw)
        self.assertEqual(self.output.read_bytes(), b"original target")

    def test_interrupted_write_is_cleaned_up(self):
        raw = (HEADER + "1,01-01-2026,Milk\r\n").encode()
        self.source.write_bytes(raw)

        def partial_write(path, payload):
            with path.open("wb") as stream:
                stream.write(payload[:5])
            raise OSError("disk full")

        with patch.object(Path, "write_bytes", partial_write), self.assertRaises(OSError):
            convert_csv(self.source, self.output, "gbk")
        self.assertEqual(list(self.root.iterdir()), [self.source])
        self.assertEqual(self.source.read_bytes(), raw)

    def test_cli_reports_success_and_failure(self):
        args = [str(self.source), str(self.output), "--encoding", "GB18030"]
        self.source.write_bytes((HEADER + "0001,01-01-2026,牛奶\r\n").encode("gb18030"))
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(args), 0)
        self.assertIn("UTF-8 BOM", out.getvalue())
        with redirect_stderr(io.StringIO()) as err:
            self.assertNotEqual(main(args), 0)
        self.assertIn("already exists", err.getvalue())
