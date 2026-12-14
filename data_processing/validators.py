"""Shared validation rules for CSV imports and web record editing."""

import re
import unicodedata
from datetime import date, datetime

from backend.exceptions import ValidationError

SUPPORTED_DATE_FORMATS = {"%d-%m-%Y", "%Y-%m-%d"}
_CSV_DATE_PATTERNS = {
    "%d-%m-%Y": (r"[0-9]{2}-[0-9]{2}-[0-9]{4}", "DD-MM-YYYY"),
    "%Y-%m-%d": (r"[0-9]{4}-[0-9]{2}-[0-9]{2}", "YYYY-MM-DD"),
}
_MISSING_MARKERS = {"null", "nan", "n/a", "#n/a"}


def _text(value: object, label: str) -> str:
    """Reject non-text values and controls before whitespace normalisation."""
    if not isinstance(value, str):
        raise ValidationError(f"{label} must be text.")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value):
        raise ValidationError(f"{label} contains a control or invisible format character.")
    result = value.strip()
    if not result:
        raise ValidationError(f"{label} is required.")
    return result


def validate_member(value: object) -> str:
    """Return a trimmed identifier without converting it to a number."""
    result = _text(value, "Member number")
    if len(result) > 64:
        raise ValidationError("Member number must contain at most 64 characters.")
    return result


def validate_item(value: object) -> str:
    """Use NFKC, case folding and collapsed spaces; do not merge similar names."""
    original = _text(value, "Item description")
    if len(original) > 200:
        raise ValidationError("Item description must contain at most 200 characters.")
    result = " ".join(unicodedata.normalize("NFKC", original).casefold().split())
    if not result or len(result) > 200:
        raise ValidationError("Normalised item description must contain 1 to 200 characters.")
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in result):
        raise ValidationError("Normalised item description contains an invalid character.")
    return result


def validate_date(value: object, date_format: str = "%d-%m-%Y") -> date:
    """Parse the selected date format only; never infer day/month order."""
    if date_format not in SUPPORTED_DATE_FORMATS:
        raise ValidationError("Choose DD-MM-YYYY or ISO YYYY-MM-DD as the date format.")
    if isinstance(value, datetime):
        raise ValidationError("A transaction date must not include a time.")
    if isinstance(value, date):
        return value
    value_text = _text(value, "Transaction date")
    try:
        return datetime.strptime(value_text, date_format).date()
    except (ValueError, OverflowError) as exc:
        raise ValidationError(f"Transaction date does not match {date_format}.") from exc


def _csv_text(value: object, label: str) -> str:
    """Reject whole-cell placeholders and corrupt text without guessing replacements."""
    text = _text(value, label)
    if "\ufffd" in value or "\u2028" in value or "\u2029" in value:
        raise ValidationError(f"{label} contains a replacement character or line separator.")
    if unicodedata.normalize("NFKC", text).casefold() in _MISSING_MARKERS:
        raise ValidationError(f"{label} contains a missing-value marker.")
    return text


def validate_csv_member(value: object) -> str:
    """Check the identifier syntax without converting leading zeroes to integers."""
    member = _csv_text(value, "Member number")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", member):
        raise ValidationError(
            "Member number must be 1–64 ASCII letters, digits, hyphens or underscores "
            "and start with a letter or digit."
        )
    return member


def validate_csv_item(value: object) -> str:
    """Keep meaningful punctuation and multilingual names, but reject formula prefixes."""
    item = validate_item(_csv_text(value, "Item description"))
    if item.startswith(("=", "+", "-", "@")):
        raise ValidationError("Item description must not start with =, +, - or @.")
    if not any(char.isalnum() for char in item):
        raise ValidationError("Item description must contain a letter or a number.")
    return item


def csv_compatibility_issues(member_number: str, item_description: str) -> tuple[str, ...]:
    """Report fields that would fail a raw CSV round trip without changing historical rows.

    Persisted dates already have a calendar type and the exporter renders them as ISO dates.
    """
    issues = []
    for check, value in (
        (validate_csv_member, member_number),
        (validate_csv_item, item_description),
    ):
        try:
            check(value)
        except ValidationError as exc:
            issues.append(str(exc))
    return tuple(issues)


def validate_csv_date(value: object, date_format: str) -> date:
    """Distinguish incorrect date layout from impossible calendar dates."""
    if date_format not in _CSV_DATE_PATTERNS:
        raise ValidationError("Choose DD-MM-YYYY or YYYY-MM-DD as the date format.")
    pattern, example = _CSV_DATE_PATTERNS[date_format]
    text = _csv_text(value, "Transaction date")
    if not re.fullmatch(pattern, text):
        raise ValidationError(f"Transaction date must match {example}, including leading zeroes.")
    try:
        return datetime.strptime(text, date_format).date()
    except (ValueError, OverflowError) as exc:
        raise ValidationError("Transaction date is not a valid calendar date.") from exc
