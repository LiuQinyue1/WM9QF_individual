"""Preview and atomically import explicitly selected cleaning policies."""

import hashlib
import re

from django.db import IntegrityError, transaction

from backend.activity_logger import record_activity
from backend.config import limit
from backend.contracts import ImportedBatch, RecordImporter
from backend.domain import CleanResult
from backend.exceptions import ConflictError, ValidationError
from data_processing.cleaner import DataCleaner
from data_processing.import_worker import isolated_preview
from data_processing.loader import DataLoader
from database.models import DatasetRevision, ImportOperation


class ImportService:
    """Apply cleaning policies and commit records with idempotent audit history."""

    RULE_VERSION = DataCleaner.RULE_VERSION
    # Preserve the original fingerprint namespace across validation upgrades.
    # The applied cleaning rules are independently recorded in the batch summary.
    FINGERPRINT_NAMESPACE = "basket-cleaning-v1"

    def __init__(self, repository: RecordImporter, *, loader: DataLoader | None = None) -> None:
        """Use web limits unless the local transfer command supplies its own loader."""
        self.repository = repository
        self.loader = loader

    def preview(
        self, content: bytes, date_format: str, duplicate_policy: str,
        *, rule_version: str = RULE_VERSION,
    ) -> CleanResult:
        """Return cleaned data and rejection details without persistent writes."""
        loader = self.loader or DataLoader(
            max_bytes=limit("upload_bytes"),
            max_rows=limit("import_rows"),
            max_field_length=limit("field_length"),
        )
        cleaner = DataCleaner(
            date_format=date_format, duplicate_policy=duplicate_policy, rule_version=rule_version
        )
        return isolated_preview(content, loader, cleaner)

    @staticmethod
    def dataset_revision() -> str:
        """Capture the version before preview, including a freshly flushed database."""
        revision = DatasetRevision.objects.filter(pk=1).values_list("token", flat=True).first()
        return str(revision) if revision is not None else "uninitialised"

    @staticmethod
    def require_complete(result: CleanResult) -> None:
        """Disallow partial imports when there is no interactive confirmation."""
        if result.rejected:
            first = result.rejected[0]
            raise ValidationError(
                f"{len(result.rejected)} rejected row(s). First error at line "
                f"{first['source_row']}: {first['reason']} No records imported."
            )

    def commit(
        self,
        content: bytes,
        *,
        date_format: str,
        duplicate_policy: str,
        mode: str,
        source_name: str,
        actor: object,
        operation_token: str | None = None,
        expected_revision: str | None = None,
        require_all_rows: bool = False,
    ) -> tuple[ImportedBatch, CleanResult]:
        """Commit one validated import and its audit event in a transaction."""
        token_hash = None
        if operation_token is not None:
            if (
                not isinstance(operation_token, str)
                or re.fullmatch(r"[0-9a-f]{64}", operation_token) is None
            ):
                raise ValidationError("Invalid import confirmation token. Preview the CSV again.")
            token_hash = hashlib.sha256(operation_token.encode("ascii")).hexdigest()
        result = self.preview(content, date_format, duplicate_policy)
        if require_all_rows:
            self.require_complete(result)
        if not result.records:
            raise ValidationError("No valid records remain. The database was not changed.")
        if mode not in {"append", "replace"}:
            raise ValidationError("Invalid import mode.")
        source_hash = hashlib.sha256(content).hexdigest()
        fingerprint = hashlib.sha256(
            f"{source_hash}|{date_format}|{duplicate_policy}|{self.FINGERPRINT_NAMESPACE}".encode()
        ).hexdigest()
        with transaction.atomic():
            if token_hash is not None:
                try:
                    # A savepoint keeps the outer transaction usable after a
                    # unique-token conflict; failed imports roll back the claim.
                    with transaction.atomic():
                        ImportOperation.objects.create(token_hash=token_hash, actor=actor)
                except IntegrityError as exc:
                    if ImportOperation.objects.filter(token_hash=token_hash).exists():
                        raise ConflictError(
                            "This import confirmation was already used. Preview the CSV again."
                        ) from exc
                    raise
            # The token claim has acquired SQLite's write lock. Check the preview
            # version here so a conflict rolls back the claim before any deletion.
            if mode == "replace" and expected_revision != self.dataset_revision():
                raise ConflictError(
                    "The dataset has changed since this preview. Nothing was replaced. "
                    "Preview the CSV again before confirming."
                )
            batch = self.repository.import_records(
                result.records,
                fingerprint=fingerprint,
                source_hash=source_hash,
                source_name=source_name[:200],
                duplicate_policy=duplicate_policy,
                date_format=date_format,
                summary=result.summary,
                actor=actor,
                mode=mode,
            )
            record_activity(
                actor,
                "dataset_imported",
                str(batch.pk),
                mode=mode,
                accepted=len(result.records),
                rejected=len(result.rejected),
                policy=duplicate_policy,
            )
        return batch, result
