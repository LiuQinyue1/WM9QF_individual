"""Persistent business entities; migrations are the schema source of truth."""

from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class Member(models.Model):
    """A loyalty member, identified by the member number in the source data."""

    member_number = models.CharField(primary_key=True, max_length=64)

    class Meta:
        db_table = "members"
        constraints = [
            models.CheckConstraint(condition=~Q(member_number=""), name="member_not_blank"),
        ]

    def __str__(self) -> str:
        """Return the member number."""
        return self.member_number


class Item(models.Model):
    """A distinct product name after cleaning."""

    name = models.CharField(max_length=200, unique=True)

    class Meta:
        db_table = "items"
        constraints = [
            models.CheckConstraint(condition=~Q(name=""), name="item_name_not_blank"),
        ]

    def __str__(self) -> str:
        """Return the product name."""
        return self.name


class BasketTransaction(models.Model):
    """One basket: every item a member bought on one date."""

    member = models.ForeignKey(
        Member, on_delete=models.PROTECT, db_column="member_number", related_name="transactions"
    )
    date = models.DateField(db_index=True)

    class Meta:
        db_table = "transactions"
        constraints = [
            models.UniqueConstraint(fields=["member", "date"], name="one_member_date_basket"),
        ]
        ordering = ["date", "member_id", "id"]


class BasketItem(models.Model):
    """One purchased item line within a basket, with an edit version."""

    transaction = models.ForeignKey(
        BasketTransaction, on_delete=models.CASCADE, related_name="records"
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="records")
    source_row = models.PositiveIntegerField(default=0)
    version = models.PositiveIntegerField(default=1)

    class Meta:
        db_table = "basket_items"
        permissions = [
            ("import_basketitem", "Can import basket records"),
            ("export_basketitem", "Can export basket records"),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(version__gte=1), name="record_version_positive"),
        ]
        ordering = ["transaction__date", "transaction__member_id", "id"]


class ImportBatch(models.Model):
    """Provenance and cleaning settings of one committed import."""

    fingerprint = models.CharField(max_length=64, unique=True)
    source_name = models.CharField(max_length=200)
    source_hash = models.CharField(max_length=64)
    duplicate_policy = models.CharField(max_length=20)
    date_format = models.CharField(max_length=32)
    summary = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="basket_imports",
    )

    class Meta:
        db_table = "import_batches"
        ordering = ["-created_at", "-id"]


class ImportOperation(models.Model):
    """One-use import confirmations survive replacement of the basket dataset."""

    token_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="basket_import_operations",
    )

    class Meta:
        db_table = "import_operations"
        ordering = ["-created_at", "-id"]


class AuditEvent(models.Model):
    """One recorded user action with non-sensitive details."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="basket_audits",
    )
    action = models.CharField(max_length=64)
    object_id = models.CharField(max_length=100, blank=True)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "audit_events"
        ordering = ["-created_at", "-id"]


class DatasetRevision(models.Model):
    """A shared identifier for the current basket data, independent of audit history."""

    token = models.UUIDField(default=uuid4, editable=False)

    class Meta:
        db_table = "dataset_revision"
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="one_dataset_revision"),
        ]

    @classmethod
    def advance(cls) -> None:
        """Change the token inside the same transaction as a successful repository write."""
        cls.objects.update_or_create(pk=1, defaults={"token": uuid4()})
