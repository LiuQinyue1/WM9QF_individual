"""Small repository contracts used by services and test substitutes."""

from collections.abc import Iterable
from typing import Protocol

from .domain import BasketRecord, FilterCriteria


class RecordReader(Protocol):
    """Read complete selections without exposing the ORM to analysis code."""

    def all_records(
        self, filters: FilterCriteria, *, max_records: int | None = None
    ) -> list[BasketRecord]:
        """Return all observations in matching baskets or reject an oversized selection."""
        ...


class RecordWriter(Protocol):
    """Define the record mutation operations required by services."""

    def add(self, record: BasketRecord) -> BasketRecord:
        """Create and return a persisted record."""
        ...

    def update(
        self, record_id: int, record: BasketRecord, expected_version: int
    ) -> BasketRecord:
        """Update a record when its stored version matches expectations."""
        ...

    def delete(self, record_id: int, expected_version: int) -> None:
        """Delete a record when its stored version matches expectations."""
        ...


class ImportedBatch(Protocol):
    """The import audit and session history need only the saved batch identifier."""

    @property
    def pk(self) -> int:
        """Return the saved batch identifier."""


class RecordImporter(Protocol):
    """Persist a complete batch together with its provenance and cleaning policy."""

    def import_records(
        self,
        records: Iterable[BasketRecord],
        *,
        fingerprint: str,
        source_hash: str,
        source_name: str,
        duplicate_policy: str,
        date_format: str,
        summary: dict[str, int | str],
        actor: object = None,
        mode: str = "append",
    ) -> ImportedBatch:
        """Store the batch and return its saved record."""
