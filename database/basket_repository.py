"""ORM writes and complete-basket selection through Django's connection."""

from collections.abc import Iterable
from contextlib import nullcontext
from datetime import date
from itertools import islice

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Model, QuerySet

from backend.domain import BasketRecord, FilterCriteria
from backend.exceptions import (
    ConflictError,
    DuplicateImportError,
    ResourceLimitError,
    ValidationError,
)

from .models import BasketItem, BasketTransaction, DatasetRevision, ImportBatch, Item, Member


def _insert_chunks(model: type[Model], objects: Iterable, size: int) -> None:
    """Bound the number of live ORM objects as well as the SQL statement size."""
    iterator = iter(objects)
    while chunk := list(islice(iterator, size)):
        model.objects.bulk_create(chunk, batch_size=size)


class BasketRepository:
    """Persist retained observations; repeated items in a basket are legitimate rows."""

    @staticmethod
    def _record(row: BasketItem) -> BasketRecord:
        return BasketRecord(
            member_number=row.transaction.member_id,
            transaction_date=row.transaction.date,
            item_description=row.item.name,
            source_row=row.source_row,
            record_id=row.pk,
            version=row.version,
        )

    @staticmethod
    def _validate_record(record: BasketRecord) -> None:
        # The public service owns normalisation. These guards protect the contract.
        if not isinstance(record.member_number, str) or not 1 <= len(record.member_number) <= 64:
            raise ValidationError("Member number must contain 1 to 64 characters.")
        if (
            not isinstance(record.item_description, str)
            or not 1 <= len(record.item_description) <= 200
        ):
            raise ValidationError("Item description must contain 1 to 200 characters.")
        if type(record.transaction_date) is not date:
            raise ValidationError("Transaction date must be a date value.")
        if type(record.source_row) is not int or record.source_row < 0:
            raise ValidationError("Source row must be a non-negative integer.")

    def queryset(self, filters: FilterCriteria) -> QuerySet:
        """Calculate item frequency in eligible baskets, then return all matching rows."""
        filters.validate()
        baskets = BasketTransaction.objects.order_by()
        if filters.member_number:
            baskets = baskets.filter(member_id=filters.member_number)
        if filters.start_date:
            baskets = baskets.filter(date__gte=filters.start_date)
        if filters.end_date:
            baskets = baskets.filter(date__lte=filters.end_date)
        if filters.min_basket_size or filters.max_basket_size:
            baskets = baskets.alias(size=Count("records__item_id", distinct=True))
            if filters.min_basket_size:
                baskets = baskets.filter(size__gte=filters.min_basket_size)
            if filters.max_basket_size:
                baskets = baskets.filter(size__lte=filters.max_basket_size)

        rows = BasketItem.objects.filter(transaction__in=baskets)
        if filters.item_description or filters.min_item_frequency:
            matching = rows.order_by()
            if filters.item_exact and filters.item_description:
                matching = matching.filter(item__name__iexact=filters.item_description)
            elif filters.item_description:
                matching = matching.filter(item__name__icontains=filters.item_description)
            if filters.min_item_frequency:
                frequent = (
                    matching.values("item_id")
                    .annotate(frequency=Count("transaction_id", distinct=True))
                    .filter(frequency__gte=filters.min_item_frequency)
                )
                matching = matching.filter(item_id__in=frequent.values("item_id"))
            # A basket with two matching items must still contribute each original row once.
            rows = BasketItem.objects.filter(transaction_id__in=matching.values("transaction_id"))
        return rows.select_related(
            "transaction", "item"
        ).order_by("transaction__date", "transaction__member_id", "id")

    def all_records(
        self, filters: FilterCriteria, *, max_records: int | None = None
    ) -> list[BasketRecord]:
        """Check the budget and project the matching rows from one SQLite snapshot."""
        # Unbounded reads already use a single SELECT. Only count + read needs a transaction.
        snapshot = transaction.atomic() if max_records is not None else nullcontext()
        with snapshot:
            rows = self.queryset(filters)
            if max_records is not None and rows.count() > max_records:
                raise ResourceLimitError(
                    "This selection exceeds the analysis budget. Narrow the member, item, date "
                    "or basket size filters. All your records are still stored."
                )
            values = rows.values_list(
                "transaction__member_id", "transaction__date", "item__name",
                "source_row", "pk", "version",
            )
            return [BasketRecord(*row) for row in values.iterator(chunk_size=2000)]

    @transaction.atomic
    def ranked_members(self, filters: FilterCriteria, max_records: int) -> list[dict]:
        """Aggregate the complete member export in SQLite on one bounded snapshot."""
        rows = self.queryset(filters).order_by()
        if rows.count() > max_records:
            raise ResourceLimitError("Narrow the filters before exporting member activity.")
        return list(
            rows.values(member=F("transaction__member_id"))
            .annotate(baskets=Count("transaction_id", distinct=True), records=Count("pk"))
            .order_by("-baskets", "-records", "member")
        )

    def get(self, record_id: int) -> BasketRecord:
        """Return one record by id, or raise a conflict if it was deleted."""
        try:
            row = BasketItem.objects.select_related("transaction", "item").get(pk=record_id)
        except BasketItem.DoesNotExist as exc:
            raise ConflictError("This record no longer exists. Refresh the records page.") from exc
        return self._record(row)

    @staticmethod
    def _parents(record: BasketRecord) -> tuple[BasketTransaction, Item]:
        """Find or create the member, item and basket for a record."""
        member, _ = Member.objects.get_or_create(member_number=record.member_number)
        item, _ = Item.objects.get_or_create(name=record.item_description)
        basket, _ = BasketTransaction.objects.get_or_create(
            member=member, date=record.transaction_date
        )
        return basket, item

    @staticmethod
    def _cleanup(basket_id: int, member_number: str, item_id: int) -> None:
        """Remove a basket, member or item that no longer has any records."""
        BasketTransaction.objects.filter(pk=basket_id, records__isnull=True).delete()
        Member.objects.filter(pk=member_number, transactions__isnull=True).delete()
        Item.objects.filter(pk=item_id, records__isnull=True).delete()

    @transaction.atomic
    def add(self, record: BasketRecord) -> BasketRecord:
        """Insert a validated record and advance the dataset revision."""
        self._validate_record(record)
        basket, item = self._parents(record)
        row = BasketItem.objects.create(
            transaction=basket, item=item, source_row=record.source_row,
        )
        DatasetRevision.advance()
        return self._record(row)

    @transaction.atomic
    def update(self, record_id: int, record: BasketRecord, expected_version: int) -> BasketRecord:
        """Replace a record only if the expected version is still current."""
        self._validate_record(record)
        try:
            old = BasketItem.objects.select_related("transaction").get(pk=record_id)
        except BasketItem.DoesNotExist as exc:
            raise ConflictError("This record no longer exists. Refresh the records page.") from exc
        if old.version != expected_version:
            raise ConflictError("This record changed. Refresh it before editing.")
        basket, item = self._parents(record)
        changed = BasketItem.objects.filter(pk=record_id, version=expected_version).update(
            transaction=basket, item=item, version=F("version") + 1,
        )
        if changed != 1:
            raise ConflictError("This record changed. Refresh it before editing.")
        self._cleanup(old.transaction_id, old.transaction.member_id, old.item_id)
        DatasetRevision.advance()
        return self.get(record_id)

    @transaction.atomic
    def delete(self, record_id: int, expected_version: int) -> None:
        """Delete a record only if the expected version is still current."""
        try:
            old = BasketItem.objects.select_related("transaction").get(pk=record_id)
        except BasketItem.DoesNotExist as exc:
            raise ConflictError("This record no longer exists. Refresh the records page.") from exc
        if old.version != expected_version:
            raise ConflictError("This record changed. Refresh it before deleting.")
        deleted, _ = BasketItem.objects.filter(pk=record_id, version=expected_version).delete()
        if deleted != 1:
            raise ConflictError("This record changed. Refresh it before deleting.")
        self._cleanup(old.transaction_id, old.transaction.member_id, old.item_id)
        DatasetRevision.advance()

    def import_records(
        self,
        records: Iterable[BasketRecord],
        *,
        fingerprint: str,
        source_hash: str,
        source_name: str,
        duplicate_policy: str,
        date_format: str,
        summary: dict,
        actor: object = None,
        mode: str = "append",
    ) -> ImportBatch:
        """Store one cleaned batch with its provenance, appending or replacing."""
        if mode not in {"append", "replace"}:
            raise ValidationError("Choose append or replace import mode.")
        rows = list(records)
        if not rows:
            raise ValidationError("The dataset contains no valid records to import.")
        for record in rows:
            self._validate_record(record)
        try:
            with transaction.atomic():
                if mode == "replace":
                    # Authentication and audit history are deliberately retained.
                    BasketItem.objects.all().delete()
                    BasketTransaction.objects.all().delete()
                    Item.objects.all().delete()
                    Member.objects.all().delete()
                    ImportBatch.objects.all().delete()
                if ImportBatch.objects.filter(fingerprint=fingerprint).exists():
                    raise DuplicateImportError(
                        "This source with these cleaning settings was already imported."
                    )
                batch = ImportBatch.objects.create(
                    fingerprint=fingerprint,
                    source_hash=source_hash,
                    source_name=source_name[:200],
                    duplicate_policy=duplicate_policy,
                    date_format=date_format,
                    summary=summary,
                    actor=actor,
                )
                member_names = {record.member_number for record in rows}
                item_names = {record.item_description for record in rows}
                existing_members = set(Member.objects.values_list("member_number", flat=True))
                existing_items = set(Item.objects.values_list("name", flat=True))
                Member.objects.bulk_create([
                    Member(member_number=name) for name in sorted(member_names - existing_members)
                ], batch_size=500)
                Item.objects.bulk_create([
                    Item(name=name) for name in sorted(item_names - existing_items)
                ], batch_size=500)
                item_ids = dict(Item.objects.values_list("name", "pk"))
                basket_keys = {(record.member_number, record.transaction_date) for record in rows}
                existing_baskets = {
                    (member, day): pk for member, day, pk
                    in BasketTransaction.objects.values_list("member_id", "date", "pk")
                }
                new_keys = sorted(basket_keys - existing_baskets.keys())
                _insert_chunks(BasketTransaction, (
                    BasketTransaction(member_id=member, date=day) for member, day in new_keys
                ), 300)
                basket_ids = {
                    (member, day): pk for member, day, pk
                    in BasketTransaction.objects.values_list("member_id", "date", "pk")
                }
                before = BasketItem.objects.count()
                _insert_chunks(BasketItem, (
                    BasketItem(
                        transaction_id=basket_ids[(record.member_number, record.transaction_date)],
                        item_id=item_ids[record.item_description],
                        source_row=record.source_row,
                    )
                    for record in rows
                ), 500)
                if BasketItem.objects.count() != before + len(rows):
                    raise IntegrityError(
                        "Unexpected import row count. The entire batch was rolled back."
                    )
                DatasetRevision.advance()
                return batch
        except IntegrityError as exc:
            # A concurrent attempt may have claimed the unique fingerprint.
            if mode == "append" and ImportBatch.objects.filter(fingerprint=fingerprint).exists():
                raise DuplicateImportError(
                    "This source with these cleaning settings was already imported."
                ) from exc
            raise
