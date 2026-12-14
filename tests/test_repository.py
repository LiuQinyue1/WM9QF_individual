"""Database behaviour, import atomicity and complete-basket filtering."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from backend.domain import BasketRecord, FilterCriteria
from backend.exceptions import ConflictError, DuplicateImportError, ValidationError
from database.basket_repository import BasketRepository
from database.models import AuditEvent, BasketItem, BasketTransaction, ImportBatch, Item, Member


class RepositoryTests(TestCase):
    def setUp(self):
        self.repository = BasketRepository()

    @staticmethod
    def record(member="1001", day=date(2015, 1, 1), item="whole milk", source_row=2):
        return BasketRecord(member, day, item, source_row=source_row)

    def import_rows(self, rows, fingerprint="a" * 64, **options):
        return self.repository.import_records(
            rows, fingerprint=fingerprint, source_hash="b" * 64,
            source_name="groceries.csv", duplicate_policy="preserve",
            date_format="%d/%m/%Y", summary={"retained_rows": len(rows)}, **options,
        )

    def test_add_get_update_delete_and_cleanup(self):
        original = self.repository.add(self.record())
        self.assertEqual(self.repository.get(original.record_id), original)
        changed = self.repository.update(
            original.record_id, self.record("2002", date(2015, 2, 2), "bread"), 1,
        )
        self.assertEqual((changed.member_number, changed.item_description, changed.version),
                         ("2002", "bread", 2))
        self.assertEqual(changed.source_row, original.source_row)
        self.assertEqual(Member.objects.count(), 1)
        self.assertEqual(Item.objects.count(), 1)
        self.assertEqual(BasketTransaction.objects.count(), 1)
        self.repository.delete(changed.record_id, expected_version=2)
        self.assertFalse(BasketItem.objects.exists())
        self.assertFalse(BasketTransaction.objects.exists())
        self.assertFalse(Member.objects.exists())
        self.assertFalse(Item.objects.exists())

    def test_batch_size_limits_live_objects_and_missing_second_chunk_rolls_back(self):
        from django.db import IntegrityError

        original = self.repository.add(self.record(item="original"))
        sizes = []
        insert = BasketItem.objects.bulk_create

        def skip_second(rows, **options):
            sizes.append(len(rows))
            return insert(rows, **options) if len(sizes) == 1 else []

        with patch.object(BasketItem.objects, "bulk_create", side_effect=skip_second):
            with self.assertRaises(IntegrityError):
                self.import_rows([self.record()] * 501, mode="replace")
        self.assertEqual(sizes, [500, 1])
        self.assertEqual(self.repository.get(original.record_id), original)
        self.assertEqual(BasketItem.objects.count(), 1)
        self.assertFalse(ImportBatch.objects.exists())

    def test_stale_edits_and_deletes_do_not_overwrite_data(self):
        original = self.repository.add(self.record())
        self.repository.update(original.record_id, self.record(item="bread"), 1)
        with self.assertRaises(ConflictError):
            self.repository.update(original.record_id, self.record(item="butter"), 1)
        with self.assertRaises(ConflictError):
            self.repository.delete(original.record_id, 1)
        current = self.repository.get(original.record_id)
        self.assertEqual((current.item_description, current.version), ("bread", 2))
        self.assertFalse(Item.objects.filter(name="butter").exists())

    def test_unknown_record_is_a_conflict(self):
        for operation in (
            lambda: self.repository.get(999),
            lambda: self.repository.update(999, self.record(), 1),
            lambda: self.repository.delete(999, 1),
        ):
            with self.assertRaises(ConflictError):
                operation()

    def test_repeated_items_are_observations_in_one_basket(self):
        self.import_rows([self.record(), self.record(source_row=3)])
        self.assertEqual(BasketItem.objects.count(), 2)
        self.assertEqual(BasketTransaction.objects.count(), 1)
        self.assertEqual(Item.objects.count(), 1)
        self.assertEqual([row.source_row for row in self.repository.all_records(FilterCriteria())],
                         [2, 3])

    def test_filters_select_complete_baskets_and_combine_with_and(self):
        self.import_rows([
            self.record(item="whole milk"), self.record(item="bread"),
            self.record(day=date(2015, 1, 2), item="butter"),
            self.record("2002", item="whole milk"),
        ])
        matches = self.repository.all_records(FilterCriteria(
            member_number="1001", item_description="MILK",
            start_date=date(2015, 1, 1), end_date=date(2015, 1, 1),
        ))
        self.assertEqual({row.item_description for row in matches}, {"whole milk", "bread"})
        self.assertEqual(len(self.repository.all_records(FilterCriteria(item_description="milk"))), 3)
        self.assertEqual(self.repository.queryset(FilterCriteria(member_number="100")).count(), 0)
        with self.assertRaises(ValidationError):
            self.repository.all_records(FilterCriteria(start_date=date(2015, 1, 2),
                                                        end_date=date(2015, 1, 1)))

    def test_injection_text_is_stored_and_queried_as_data(self):
        payload = "' OR 1=1 --"
        self.repository.add(self.record(member=payload, item="'); DROP TABLE items; --"))
        self.repository.add(self.record())
        matches = self.repository.all_records(FilterCriteria(member_number=payload))
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0].item_description, "'); DROP TABLE items; --")
        self.assertEqual(Item.objects.count(), 2)

    def test_projected_dataset_keeps_source_id_date_and_edit_version(self):
        first = self.repository.add(self.record("001", date(2024, 2, 29), "milk", 44))
        second = self.repository.add(self.record("001", date(2024, 2, 29), "coffee", 57))
        updated = self.repository.update(
            first.record_id, self.record("001", date(2024, 2, 29), "bread"), first.version
        )
        with self.assertNumQueries(1):
            batch = self.repository.all_records(FilterCriteria(item_description="bread"))
        self.assertEqual(batch, [updated, second])

    def test_same_fingerprint_cannot_append_twice(self):
        first = self.import_rows([self.record()])
        with self.assertRaises(DuplicateImportError):
            self.import_rows([self.record()])
        self.assertEqual(BasketItem.objects.count(), 1)
        self.assertEqual(ImportBatch.objects.get().pk, first.pk)

    def test_append_keeps_existing_data_and_merges_basket_keys(self):
        self.import_rows([self.record()])
        self.import_rows([self.record(item="bread")], fingerprint="c" * 64)
        self.assertEqual(BasketItem.objects.count(), 2)
        self.assertEqual(BasketTransaction.objects.count(), 1)
        self.assertEqual(ImportBatch.objects.count(), 2)

    def test_import_failure_rolls_back_all_business_entities_and_batch(self):
        with patch.object(BasketItem.objects, "bulk_create", side_effect=RuntimeError("write failed")):
            with self.assertRaises(RuntimeError):
                self.import_rows([self.record()])
        for model in (BasketItem, BasketTransaction, Item, Member, ImportBatch):
            self.assertEqual(model.objects.count(), 0)

    def test_explicit_replace_allows_same_fingerprint_and_keeps_security_history(self):
        operator = get_user_model().objects.create_user(username="operator")
        event = AuditEvent.objects.create(actor=operator, action="import", object_id="old")
        self.import_rows([self.record()], actor=operator)
        batch = self.import_rows([self.record("2002", item="bread")], actor=operator, mode="replace")
        self.assertEqual(BasketItem.objects.count(), 1)
        self.assertEqual(self.repository.all_records(FilterCriteria())[0].member_number, "2002")
        self.assertEqual(ImportBatch.objects.count(), 1)
        self.assertEqual(batch.actor_id, operator.pk)
        self.assertTrue(AuditEvent.objects.filter(pk=event.pk).exists())
        self.assertTrue(get_user_model().objects.filter(pk=operator.pk).exists())

    def test_failed_replace_restores_previous_data_and_batch(self):
        batch = self.import_rows([self.record()])
        with patch.object(BasketItem.objects, "bulk_create", side_effect=RuntimeError("write failed")):
            with self.assertRaises(RuntimeError):
                self.import_rows([self.record("2002", item="bread")], mode="replace")
        self.assertEqual(ImportBatch.objects.get().pk, batch.pk)
        self.assertEqual(self.repository.all_records(FilterCriteria())[0].member_number, "1001")
        self.assertFalse(Item.objects.filter(name="bread").exists())

    def test_invalid_record_cannot_partially_create_parents(self):
        with self.assertRaises(ValidationError):
            self.repository.add(self.record(item=""))
        self.assertFalse(Member.objects.exists())
        self.assertFalse(BasketTransaction.objects.exists())

