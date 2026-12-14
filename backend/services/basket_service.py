"""Record use cases and audit events share one database transaction."""

from django.db import transaction

from backend.activity_logger import record_activity
from backend.contracts import RecordWriter
from backend.domain import BasketRecord
from data_processing.validators import validate_csv_item, validate_csv_member, validate_date


class BasketService:
    """Validate record mutations and keep their audit events atomic."""

    def __init__(self, repository: RecordWriter) -> None:
        """Use the supplied repository for persistent record operations."""
        self.repository = repository

    @staticmethod
    def validate(record: BasketRecord) -> BasketRecord:
        """Build a record from validated member, date, and item values."""
        return BasketRecord(
            validate_csv_member(record.member_number),
            validate_date(record.transaction_date),
            validate_csv_item(record.item_description),
            source_row=record.source_row,
        )

    def add(self, record: BasketRecord, actor: object) -> BasketRecord:
        """Create a validated record and its audit event."""
        record = self.validate(record)
        with transaction.atomic():
            created = self.repository.add(record)
            record_activity(actor, "record_added", str(created.record_id))
        return created

    def update(
        self, record_id: int, record: BasketRecord, expected_version: int, actor: object
    ) -> BasketRecord:
        """Update a validated record and audit the resulting version."""
        record = self.validate(record)
        with transaction.atomic():
            updated = self.repository.update(record_id, record, expected_version)
            record_activity(actor, "record_updated", str(record_id), version=updated.version)
        return updated

    def delete(self, record_id: int, expected_version: int, actor: object) -> None:
        """Delete a record and record the deletion in the same transaction."""
        with transaction.atomic():
            self.repository.delete(record_id, expected_version)
            record_activity(actor, "record_deleted", str(record_id))
