"""Check rejected writes, audit atomicity and recovery using isolated SQLite data."""

from dataclasses import replace
from datetime import date, datetime
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase

from backend.domain import BasketRecord, CleanResult, FilterCriteria
from backend.exceptions import ValidationError
from backend.services.basket_service import BasketService
from backend.services.import_service import ImportService
from database.basket_repository import BasketRepository
from database.models import (
    AuditEvent,
    BasketItem,
    BasketTransaction,
    DatasetRevision,
    ImportBatch,
    ImportOperation,
    Item,
    Member,
)

ROW = BasketRecord("001", date(2024, 2, 29), "tea")


class RepositoryWriteTests(TestCase):
    def setUp(self):
        self.repo = BasketRepository()
        self.original = self.repo.add(ROW)
        self.revision = DatasetRevision.objects.get(pk=1).token

    def assert_unchanged(self):
        self.assertEqual(self.repo.all_records(FilterCriteria()), [self.original])
        self.assertEqual(DatasetRevision.objects.get(pk=1).token, self.revision)
        for model in (Member, BasketTransaction, Item):
            self.assertEqual(model.objects.count(), 1, model.__name__)
        self.assertFalse(ImportBatch.objects.exists())

    def test_invalid_replacement_preserves_the_previous_dataset(self):
        for mode, rows, reason in (
            ("merge", [ROW], "mode"),
            ("replace", [], "no valid records"),
            ("replace", [ROW, replace(ROW, member_number="X" * 65)], "Member number"),
            ("replace", [replace(ROW, transaction_date=datetime(2024, 2, 29))], "date value"),
            ("replace", [replace(ROW, source_row=-1)], "Source row"),
            ("replace", [replace(ROW, source_row=True)], "Source row"),
        ):
            with self.subTest(mode=mode, rows=rows):
                with self.assertRaisesRegex(ValidationError, reason):
                    self.repo.import_records(
                        iter(rows), mode=mode, source_name="replacement.csv",
                        fingerprint="a" * 64, source_hash="b" * 64,
                        duplicate_policy="preserve", date_format="%Y-%m-%d", summary={},
                    )
                self.assert_unchanged()

    def test_audit_write_failure_reverts_each_mutation_and_revision(self):
        service = BasketService(self.repo)
        actor = get_user_model().objects.create_user("editor")
        pk = self.original.record_id
        new = BasketRecord("002", date(2024, 3, 1), "coffee")
        for operation, args in (
            (service.add, (new, actor)),
            (service.update, (pk, new, 1, actor)),
            (service.delete, (pk, 1, actor)),
        ):
            with self.subTest(operation=operation.__name__):
                with patch.object(AuditEvent.objects, "create", side_effect=IntegrityError("audit")):
                    with self.assertRaisesRegex(IntegrityError, "audit"):
                        operation(*args)
                self.assert_unchanged()
                self.assertFalse(AuditEvent.objects.exists())


class ImportGuardTests(TestCase):
    """Isolate commit decisions from the CSV worker and the repository."""

    def setUp(self):
        self.repo = Mock(spec=BasketRepository)
        self.service = ImportService(self.repo)
        self.preview = self.enterContext(patch.object(self.service, "preview"))

    def commit(self, token, mode="append"):
        return self.service.commit(
            b"sample", date_format="%Y-%m-%d", duplicate_policy="preserve",
            mode=mode, source_name="test.csv", actor=None, operation_token=token,
        )

    def test_malformed_confirmation_stops_before_csv_processing(self):
        for token in (12, "", "a" * 63, "a" * 65, "g" * 64, "A" * 64):
            with self.subTest(token=token), self.assertRaisesRegex(ValidationError, "token"):
                self.commit(token)
        self.preview.assert_not_called()
        self.repo.import_records.assert_not_called()
        self.assertFalse(ImportOperation.objects.exists())

    def test_invalid_mode_cannot_consume_a_valid_confirmation(self):
        self.preview.return_value = CleanResult([ROW], [], {})
        with self.assertRaisesRegex(ValidationError, "mode"):
            self.commit("a" * 64, mode="merge")
        self.repo.import_records.assert_not_called()
        self.assertFalse(ImportOperation.objects.exists())

    def test_claim_storage_error_is_not_misreported_as_a_replay(self):
        self.preview.return_value = CleanResult([ROW], [], {})
        with patch.object(ImportOperation.objects, "create", side_effect=IntegrityError("storage")):
            with self.assertRaisesRegex(IntegrityError, "storage"):
                self.commit("b" * 64)
        self.repo.import_records.assert_not_called()
        self.assertFalse(ImportOperation.objects.exists())


class AuditCommitTests(TransactionTestCase):
    """Use real outer commits to verify deferred logging and discarded callbacks."""

    def test_outer_rollback_drops_the_event_and_only_retry_is_logged(self):
        service = BasketService(BasketRepository())
        actor = get_user_model().objects.create_user("writer")
        with self.assertNoLogs("basket.activity", level="INFO"):
            with transaction.atomic():
                service.add(ROW, actor)
                self.assertEqual(AuditEvent.objects.count(), 1)
                transaction.set_rollback(True)
        self.assertFalse(AuditEvent.objects.exists())
        self.assertFalse(BasketItem.objects.exists())

        with self.assertLogs("basket.activity", level="INFO") as captured:
            with transaction.atomic():
                saved = service.add(ROW, actor)
                self.assertEqual(captured.records, [])
        event = AuditEvent.objects.get()
        self.assertEqual((event.actor, event.action, event.object_id),
                         (actor, "record_added", str(saved.record_id)))
        self.assertEqual(len(captured.records), 1)
        message = captured.records[0].getMessage()
        self.assertIn("action=record_added", message)
        self.assertIn(f"target={saved.record_id}", message)
        self.assertNotIn(ROW.item_description, message)
