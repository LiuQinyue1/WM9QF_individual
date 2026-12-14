"""A replayed confirmation must never replace more recently changed data."""

from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from backend.domain import BasketRecord
from backend.exceptions import ConflictError
from backend.services.import_service import ImportService
from database.basket_repository import BasketRepository
from database.models import AuditEvent, BasketItem, ImportBatch, ImportOperation


class ImportReplayTests(TestCase):
    CSV = b"Member_number,Date,itemDescription\n1001,01-01-2015,milk\n"

    def setUp(self):
        self.actor = get_user_model().objects.create_user(username="importer")
        self.repository = BasketRepository()
        self.service = ImportService(self.repository)

    def commit(self, token, content=None):
        return self.service.commit(
            self.CSV if content is None else content,
            date_format="%d-%m-%Y", duplicate_policy="preserve", mode="replace",
            source_name="groceries.csv", actor=self.actor, operation_token=token,
            expected_revision=self.service.dataset_revision(),
        )

    def test_same_confirmation_cannot_replace_intervening_changes(self):
        batch, _ = self.commit("a" * 64)
        added = self.repository.add(BasketRecord("2002", date(2015, 1, 2), "bread"))

        with self.assertRaises(ConflictError):
            self.commit("a" * 64)

        self.assertEqual(BasketItem.objects.count(), 2)
        self.assertEqual(self.repository.get(added.record_id).item_description, "bread")
        self.assertEqual(ImportBatch.objects.get().pk, batch.pk)
        self.assertEqual(ImportOperation.objects.count(), 1)
        self.assertEqual(AuditEvent.objects.filter(action="dataset_imported").count(), 1)

    def test_failure_after_replacement_rolls_back_data_and_token_claim(self):
        previous = self.repository.add(BasketRecord("old", date(2014, 1, 1), "bread"))
        with patch("backend.services.import_service.record_activity", side_effect=RuntimeError("audit failed")):
            with self.assertRaises(RuntimeError):
                self.commit("b" * 64)

        self.assertFalse(ImportOperation.objects.exists())
        self.assertFalse(ImportBatch.objects.exists())
        self.assertEqual(self.repository.get(previous.record_id).item_description, "bread")
        self.commit("b" * 64)
        self.assertEqual(ImportOperation.objects.count(), 1)
        self.assertEqual(BasketItem.objects.get().item.name, "milk")

    def test_new_confirmation_can_replace_but_retains_previous_token_claims(self):
        self.commit("c" * 64)
        replacement = b"Member_number,Date,itemDescription\n2002,02-01-2015,eggs\n"
        self.commit("d" * 64, replacement)

        with self.assertRaises(ConflictError):
            self.commit("c" * 64)

        self.assertEqual(ImportOperation.objects.count(), 2)
        self.assertEqual(BasketItem.objects.get().item.name, "eggs")
