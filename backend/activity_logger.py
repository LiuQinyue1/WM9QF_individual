"""Commit-aware audit events; never log input files or credentials."""

import logging

from django.db import transaction

from database.models import AuditEvent

logger = logging.getLogger("basket.activity")


def record_activity(actor: object, action: str, object_id: str = "", **details: object) -> None:
    """Persist an audit event and write its log entry after commit."""
    event = AuditEvent.objects.create(
        actor=actor,
        action=action,
        object_id=str(object_id),
        details=details,
    )
    actor_id = getattr(actor, "pk", None)
    transaction.on_commit(
        lambda: logger.info(
            "audit id=%s actor=%s action=%s target=%s",
            event.pk,
            actor_id,
            action,
            object_id,
        )
    )
