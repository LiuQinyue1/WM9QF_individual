"""Shared, framework-independent data contracts."""

from dataclasses import dataclass
from datetime import date

from .exceptions import ValidationError

MAX_FILTER_COUNT = 2_147_483_647


@dataclass(frozen=True)
class BasketRecord:
    """Represent one item record and its persistence metadata."""

    member_number: str
    transaction_date: date
    item_description: str
    source_row: int = 0
    record_id: int | None = None
    version: int = 1


@dataclass(frozen=True)
class FilterCriteria:
    """Select complete baskets using distinct items and basket-level frequency."""

    member_number: str = ""
    item_description: str = ""
    start_date: date | None = None
    end_date: date | None = None
    item_exact: bool = False
    min_basket_size: int | None = None
    max_basket_size: int | None = None
    min_item_frequency: int | None = None

    def validate(self) -> None:
        """Keep the form, ORM and named SQL reports on the same filter contract."""
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValidationError("Start date must not be later than end date.")
        if type(self.item_exact) is not bool:
            raise ValidationError("Exact item matching must be on or off.")
        for value in (self.min_basket_size, self.max_basket_size, self.min_item_frequency):
            if value is not None and (type(value) is not int or not 1 <= value <= MAX_FILTER_COUNT):
                raise ValidationError("Basket sizes and frequencies must be positive integers.")
        if (
            self.min_basket_size
            and self.max_basket_size
            and self.min_basket_size > self.max_basket_size
        ):
            raise ValidationError("Minimum basket size must not exceed maximum basket size.")


@dataclass
class RawDataset:
    """Keep source rows together with their content hash."""

    rows: list[dict[str, str]]
    source_hash: str


@dataclass
class CleanResult:
    """Collect accepted records, rejected rows, and cleaning counts."""

    records: list[BasketRecord]
    rejected: list[dict[str, str | int]]
    summary: dict[str, int | str]


@dataclass
class QueryResult:
    """Carry a query definition, tabular output, and truncation status."""

    name: str
    sql: str
    parameters: list
    columns: list[str]
    rows: list[tuple]
    truncated: bool = False
