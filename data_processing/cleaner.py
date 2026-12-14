"""Deterministic cleaning with explicit duplicate policy and rejection evidence."""

from collections import Counter

from backend.domain import BasketRecord, CleanResult, RawDataset
from backend.exceptions import ValidationError

from .validators import (
    SUPPORTED_DATE_FORMATS,
    validate_csv_date,
    validate_csv_item,
    validate_csv_member,
    validate_date,
    validate_item,
    validate_member,
)


class DataCleaner:
    """Keep repeated observations unless the caller explicitly selects deduplication."""

    RULE_VERSION = "basket-cleaning-v2"
    LEGACY_VERSION = "basket-cleaning-v1"
    POLICIES = {"preserve", "drop_exact"}

    def __init__(
        self, date_format: str = "%d-%m-%Y", duplicate_policy: str = "preserve",
        *, rule_version: str = RULE_VERSION,
    ) -> None:
        """Select the date format, duplicate policy and rule version."""
        if date_format not in SUPPORTED_DATE_FORMATS:
            raise ValidationError("Unsupported transaction date format.")
        if duplicate_policy not in self.POLICIES:
            raise ValidationError("Duplicate policy must be preserve or drop_exact.")
        self.date_format = date_format
        self.duplicate_policy = duplicate_policy
        self.rule_version = rule_version
        if rule_version == self.RULE_VERSION:
            self._member = validate_csv_member
            self._date = validate_csv_date
            self._item = validate_csv_item
        elif rule_version == self.LEGACY_VERSION:
            # Reconstruct a completed v1 rejection report without reclassifying old rows.
            self._member, self._date, self._item = validate_member, validate_date, validate_item
        else:
            raise ValidationError("Unknown CSV rules. Preview the file again.")

    def clean(self, raw: RawDataset) -> CleanResult:
        """Create a new result; do not mutate original rows or infer purchase quantity."""
        valid: list[BasketRecord] = []
        rejected: list[dict[str, str | int]] = []
        normalised_item_rows = 0
        for index, row in enumerate(raw.rows, start=2):
            try:
                source_row = int(row.get("source_row", index))
            except (TypeError, ValueError):
                source_row = index
            problems: list[str] = []
            member_number = ""
            item_description = ""
            transaction_date = None
            try:
                member_number = self._member(row.get("member_number", ""))
            except ValidationError as exc:
                problems.append(str(exc))
            try:
                transaction_date = self._date(row.get("transaction_date", ""), self.date_format)
            except ValidationError as exc:
                problems.append(str(exc))
            try:
                item_description = self._item(row.get("item_description", ""))
            except ValidationError as exc:
                problems.append(str(exc))
            if problems:
                rejected.append(
                    {
                        "source_row": source_row,
                        "member_number": str(row.get("member_number", "")),
                        "transaction_date": str(row.get("transaction_date", "")),
                        "item_description": str(row.get("item_description", "")),
                        "reason": " ".join(problems),
                    }
                )
                continue
            if item_description != row.get("item_description", ""):
                normalised_item_rows += 1
            valid.append(
                BasketRecord(
                    member_number=member_number,
                    transaction_date=transaction_date,
                    item_description=item_description,
                    source_row=source_row,
                )
            )

        keys = [
            (record.member_number, record.transaction_date, record.item_description)
            for record in valid
        ]
        frequencies = Counter(keys)
        duplicate_candidates = sum(count for count in frequencies.values() if count > 1)
        records: list[BasketRecord] = []
        seen: set[tuple] = set()
        for key, record in zip(keys, valid, strict=True):
            if self.duplicate_policy == "drop_exact" and key in seen:
                continue
            seen.add(key)
            records.append(record)
        summary: dict[str, int | str] = {
            "input_rows": len(raw.rows),
            "accepted_rows": len(records),
            "rejected_rows": len(rejected),
            "duplicate_candidates": duplicate_candidates,
            "duplicates_removed": len(valid) - len(records),
            "normalised_item_rows": normalised_item_rows,
            "duplicate_policy": self.duplicate_policy,
            "date_format": self.date_format,
            "rule_version": self.rule_version,
            "source_hash": raw.source_hash,
        }
        return CleanResult(records=records, rejected=rejected, summary=summary)
