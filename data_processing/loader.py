"""Bounded, strict CSV ingestion; this module never evaluates uploaded content."""

import csv
import hashlib
import io
from typing import Any, BinaryIO

from backend.domain import RawDataset
from backend.exceptions import ResourceLimitError, ValidationError


class DataLoader:
    """Read the three required columns and preserve their source line numbers."""

    HEADER_MAP = {
        "Member_number": "member_number",
        "Member number": "member_number",
        "Date": "transaction_date",
        "itemDescription": "item_description",
    }
    REQUIRED_COLUMNS = {"member_number", "transaction_date", "item_description"}

    def __init__(
        self,
        max_bytes: int = 10 * 1024 * 1024,
        max_rows: int = 100_000,
        max_field_length: int = 500,
    ) -> None:
        """Set the byte, row and field limits for one load."""
        for name, value in {
            "max_bytes": max_bytes,
            "max_rows": max_rows,
            "max_field_length": max_field_length,
        }.items():
            if type(value) is not int or value < 1:
                raise ValidationError(f"{name} must be a positive integer.")
        self.max_bytes = max_bytes
        self.max_rows = max_rows
        self.max_field_length = max_field_length

    def load(self, source: bytes | BinaryIO) -> RawDataset:
        """Return canonical raw fields; reject malformed files before any write."""
        content = self._read(source)
        decoded = self._decode(content)
        reader = csv.reader(io.StringIO(decoded, newline=""), strict=True)
        try:
            header = self._map_header(next(reader))
            rows = self._read_rows(reader, header)
        except (csv.Error, StopIteration) as exc:
            raise ValidationError("CSV syntax is invalid or the header is missing.") from exc
        return RawDataset(rows=rows, source_hash=hashlib.sha256(content).hexdigest())

    def _read(self, source: bytes | BinaryIO) -> bytes:
        """Read one extra byte to detect a stream that exceeds the upload limit."""
        if isinstance(source, bytes):
            content = source
        elif hasattr(source, "read"):
            # A short read can end on a valid row without reaching EOF.
            buffer = io.BytesIO()
            while buffer.tell() <= self.max_bytes:
                try:
                    chunk = source.read(self.max_bytes + 1 - buffer.tell())
                except (OSError, ValueError) as exc:
                    raise ValidationError("The uploaded file could not be read.") from exc
                if not isinstance(chunk, bytes):
                    raise ValidationError("The CSV upload must be a binary file stream.")
                if not chunk:
                    break
                buffer.write(chunk)
            content = buffer.getvalue()
        else:
            raise ValidationError("CSV input must be bytes or a binary file stream.")
        if len(content) > self.max_bytes:
            raise ResourceLimitError(f"CSV exceeds the {self.max_bytes}-byte upload limit.")
        return content

    @staticmethod
    def _decode(content: bytes) -> str:
        if b"\x00" in content:
            raise ValidationError("CSV files must not contain NUL bytes.")
        try:
            decoded = content.decode("utf-8-sig", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValidationError("CSV must use UTF-8 encoding; export it as UTF-8 CSV.") from exc
        if not decoded.strip():
            raise ValidationError("The uploaded CSV is empty.")
        return decoded

    def _map_header(self, header: list[str]) -> list[str]:
        """Validate both the source column names and their canonical meanings."""
        if len(header) != 3 or len(set(header)) != 3:
            raise ValidationError("CSV must contain exactly three distinct header columns.")
        if any(name not in self.HEADER_MAP for name in header):
            raise ValidationError(
                "Required CSV columns are Member_number (or Member number), Date, "
                "and itemDescription."
            )
        mapped = [self.HEADER_MAP[name] for name in header]
        if set(mapped) != self.REQUIRED_COLUMNS:
            raise ValidationError(
                "CSV headers contain a missing field or conflicting member aliases."
            )
        return mapped

    def _read_rows(self, reader: Any, header: list[str]) -> list[dict[str, str]]:
        """Use the preceding end line because quoted cells may span physical lines."""
        rows = []
        previous_line = reader.line_num
        for row in reader:
            source_line = previous_line + 1
            previous_line = reader.line_num
            if len(row) != len(header):
                raise ValidationError(
                    f"CSV record starting at line {source_line} has an incorrect column count."
                )
            if any(len(value) > self.max_field_length for value in row):
                raise ResourceLimitError(
                    f"CSV record starting at line {source_line} exceeds the field length limit."
                )
            if len(rows) >= self.max_rows:
                raise ResourceLimitError(f"CSV exceeds the {self.max_rows}-record limit.")
            canonical = dict(zip(header, row, strict=True))
            canonical["source_row"] = str(source_line)
            rows.append(canonical)
        if not rows:
            raise ValidationError("CSV contains a header but no data records.")
        return rows
