"""CSV exports with explicit machine-data and spreadsheet-viewing modes."""

import csv
import io
import unicodedata
from collections.abc import Iterable, Mapping

from backend.domain import BasketRecord


class ReportExporter:
    """Produce UTF-8 CSV without changing the source records.

    Spreadsheet mode prefixes dangerous text with an apostrophe and quotes every
    cell. This is a risk reduction for human viewing, not a universal guarantee
    across spreadsheet applications or repeated save/reopen cycles. Machine mode
    retains the original value and must not be treated as a safe spreadsheet.
    """

    @staticmethod
    def _spreadsheet_text(value: object) -> object:
        if not isinstance(value, str) or not value:
            return value
        inspected = unicodedata.normalize("NFKC", value)
        starts_formula = inspected.lstrip().startswith(("=", "+", "-", "@"))
        starts_control = unicodedata.category(inspected[0]) in {"Cc", "Cf"}
        if starts_formula or starts_control:
            return "'" + value
        return value

    def _csv(
        self, headers: Iterable[str], rows: Iterable[Iterable[object]], spreadsheet_safe: bool
    ) -> bytes:
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
        writer.writerow(headers)
        for row in rows:
            writer.writerow(
                [self._spreadsheet_text(value) for value in row] if spreadsheet_safe else row
            )
        return stream.getvalue().encode("utf-8-sig")

    @staticmethod
    def raw_row_bytes(member: str, item: str) -> int:
        """Measure one raw record without allocating a second copy of the entire CSV."""
        # ISO date (10), field quotes (6), commas (2) and CRLF (2).
        # Embedded quotes are doubled by csv.writer.
        return 20 + sum(len(value.encode("utf-8")) + value.count('"') for value in (member, item))

    def records_csv(
        self, records: Iterable[BasketRecord], spreadsheet_safe: bool = True
    ) -> bytes:
        """Use the original three field names and explicit ISO dates in exports."""
        return self._csv(
            ["Member_number", "Date", "itemDescription"],
            (
                (record.member_number, record.transaction_date.isoformat(), record.item_description)
                for record in records
            ),
            spreadsheet_safe,
        )

    def members_csv(
        self, rows: Iterable[Mapping[str, object]], spreadsheet_safe: bool = True
    ) -> bytes:
        """Export the complete ranked member summary, keeping both counting units."""
        return self._csv(
            ["Member_number", "baskets", "records"],
            ((row["member"], row["baskets"], row["records"]) for row in rows),
            spreadsheet_safe,
        )

    def rejected_csv(
        self, rejected: Iterable[Mapping[str, object]], spreadsheet_safe: bool = True
    ) -> bytes:
        """Include the unchanged rejected values, source line and all reasons."""
        headers = ["source_row", "member_number", "transaction_date", "item_description", "reason"]
        return self._csv(
            headers, ([row.get(key, "") for key in headers] for row in rejected), spreadsheet_safe
        )

    def summary_csv(self, summary: Mapping[str, object], spreadsheet_safe: bool = True) -> bytes:
        """Export named scalar metrics without mixing their measurement units."""
        return self._csv(["Metric", "Value"], summary.items(), spreadsheet_safe)
