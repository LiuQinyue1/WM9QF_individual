"""Session-bound, expiring CSV previews and explicit transactional imports."""

import hashlib
import logging
import re
import secrets
import time
from pathlib import Path

from django.conf import settings
from django.contrib import messages
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from backend.bootstrap import import_service
from backend.config import limit
from backend.domain import CleanResult
from backend.exceptions import ApplicationError, ConflictError, ImportUnavailableError, ValidationError
from backend.forms import ImportForm
from backend.permissions import require_action
from data_processing.cleaner import DataCleaner

from .common import error_response

logger = logging.getLogger("basket.imports")


def _private_path(directory: str, token: str) -> Path:
    """Resolve an opaque upload token within its private storage directory."""
    if not isinstance(token, str) or re.fullmatch(r"[0-9a-f]{64}", token) is None:
        raise ValidationError("Invalid upload reference. Preview the file again.")
    root = (settings.STORAGE_DIR / directory).resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{token}.csv"
    if path.is_symlink() or path.resolve().parent != root:
        raise ValidationError("Invalid upload reference.")
    return path


def _validate_upload_metadata(metadata: dict | None, user_id: int, *, pending: bool) -> None:
    """Reject incomplete session references before indexing or using their values."""
    if not isinstance(metadata, dict) or metadata.get("user_id") != user_id:
        raise ValidationError("No upload belongs to this session. Preview a CSV first.")
    for name in ("token", "source_hash"):
        value = metadata.get(name)
        if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
            raise ValidationError("The upload details are invalid. Preview the CSV again.")
    if (
        metadata.get("date_format") not in ("%d-%m-%Y", "%Y-%m-%d")
        or metadata.get("duplicate_policy") not in ("preserve", "drop_exact")
        or metadata.get("mode") not in ("append", "replace")
        or not isinstance(metadata.get("file_name"), str)
    ):
        raise ValidationError("The upload details are invalid. Preview the CSV again.")
    created_at = metadata.get("created_at")
    if type(created_at) not in (int, float) or not 0 < created_at <= time.time() + 60:
        raise ValidationError("The upload details are invalid. Preview the CSV again.")
    if pending and time.time() - created_at > limit("preview_minutes") * 60:
        raise ValidationError("The preview has expired. Upload the CSV again.")
    if pending and metadata.get("rule_version") != DataCleaner.RULE_VERSION:
        raise ValidationError("The CSV rules have changed. Preview the CSV again before importing.")


def _remove_private_file(path: Path) -> None:
    """Attempt cleanup without concealing the original operation's outcome."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        logger.warning("A private upload file could not be cleaned up.")


def _write_upload(path: Path, content: bytes) -> None:
    """Create one private file, removing it if writing or closing fails."""
    created = False
    completed = False
    try:
        with path.open("xb") as stream:
            created = True
            if stream.write(content) != len(content):
                raise OSError("The upload file was not completely written.")
        completed = True
    except ValueError as exc:
        raise OSError("The private upload stream could not be written.") from exc
    finally:
        if created and not completed:
            _remove_private_file(path)


def _discard_staging(metadata: dict | None, user_id: int) -> None:
    """Remove a superseded staged upload without failing the current request."""
    if not isinstance(metadata, dict) or metadata.get("user_id") != user_id:
        return
    try:
        path = _private_path("staging", metadata.get("token"))
    except (OSError, ValidationError):
        logger.warning("An old private upload reference could not be cleaned up.")
        return
    _remove_private_file(path)


def _read_upload(metadata: dict | None, user_id: int, *, pending: bool) -> bytes:
    """Read and verify a session-owned source file before further processing."""
    _validate_upload_metadata(metadata, user_id, pending=pending)
    try:
        path = _private_path("staging" if pending else "raw", metadata["token"])
        with path.open("rb") as stream:
            content = stream.read(limit("upload_bytes") + 1)
    except (OSError, ValueError) as exc:
        raise ValidationError(
            "The private source file could not be read. Check storage availability and retry, "
            "or preview the CSV again."
        ) from exc
    if hashlib.sha256(content).hexdigest() != metadata.get("source_hash"):
        raise ValidationError("The source file has changed. Preview the file again.")
    return content


def get_rejected_result(request: HttpRequest) -> CleanResult:
    """Only this authenticated browser session can export its own rejection log."""
    source = request.GET.get("source", "preview")
    if source not in {"preview", "last"}:
        raise ValidationError("Choose preview or last import rejection report.")
    pending = source == "preview"
    metadata = request.session.get("pending_import" if pending else "last_import")
    report = request.GET.get("report", "")
    if (
        not isinstance(metadata, dict)
        or not re.fullmatch(r"[0-9a-f]{32}", report)
        or report != metadata.get("report_id")
    ):
        raise ValidationError(
            "This report link has expired. Open the latest import or preview the CSV again."
        )
    content = _read_upload(metadata, request.user.pk, pending=pending)
    return import_service().preview(
        content, metadata["date_format"], metadata["duplicate_policy"],
        rule_version=metadata.get("rule_version", DataCleaner.LEGACY_VERSION),
    )


def _context(
    request: HttpRequest,
    form: ImportForm | None = None,
    preview: CleanResult | None = None,
    pending: dict | None = None,
) -> dict:
    """Build the import page context using bounded preview rows."""
    last = request.session.get("last_import")
    return {
        "form": form if form is not None else ImportForm(),
        "preview": preview,
        "preview_records": preview.records[:20] if preview else [],
        "preview_rejected": preview.rejected[:20] if preview else [],
        "pending": pending,
        "has_last_import": bool(last),
        "last_report_id": last.get("report_id") if isinstance(last, dict) else None,
        "last_summary": request.session.get("last_summary", {}),
    }


@require_action("import")
@require_http_methods(["GET", "POST"])
def imports(request: HttpRequest) -> HttpResponse:
    """Route a validated import action or display the initial upload form."""
    if request.method == "GET":
        if request.GET:
            return error_response(request, "Unexpected query parameters.")
        return render(request, "imports.html", _context(request))
    if any(len(request.POST.getlist(key)) != 1 for key in request.POST):
        return error_response(request, "Repeated form fields are not allowed.")
    action = request.POST.get("action")
    if action == "preview":
        return _preview(request)
    if action == "commit":
        return _commit(request)
    return error_response(request, "Choose preview or confirm import.")


def _preview(request: HttpRequest) -> HttpResponse:
    """Validate and stage one CSV without changing the current dataset."""
    form = ImportForm(request.POST, request.FILES)
    if set(request.FILES) != {"file"} or len(request.FILES.getlist("file")) != 1:
        return error_response(request, "Upload exactly one CSV file.")
    if not form.is_valid():
        return render(request, "imports.html", _context(request, form), status=400)
    uploaded = form.cleaned_data["file"]
    try:
        content = uploaded.read(limit("upload_bytes") + 1)
    except (OSError, ValueError):
        form.add_error(None, "The uploaded file could not be read. Select the CSV again and retry.")
        return render(request, "imports.html", _context(request, form), status=400)
    try:
        service = import_service()
        revision = service.dataset_revision() if form.cleaned_data["mode"] == "replace" else None
        result = service.preview(
            content, form.cleaned_data["date_format"], form.cleaned_data["duplicate_policy"]
        )
        token = secrets.token_hex(32)
        destination = _private_path("staging", token)
        _write_upload(destination, content)
    except (ApplicationError, DatabaseError, OSError) as exc:
        message = (
            str(exc)
            if isinstance(exc, ApplicationError)
            else "Unable to save the upload. Check storage availability, "
            "then select the CSV again and retry."
        )
        form.add_error(None, message)
        status = 503 if isinstance(exc, (DatabaseError, OSError, ImportUnavailableError)) else 400
        return render(request, "imports.html", _context(request, form), status=status)
    metadata = {
        "token": token,
        "report_id": secrets.token_hex(16),
        "dataset_revision": revision,
        "user_id": request.user.pk,
        "created_at": time.time(),
        "source_hash": hashlib.sha256(content).hexdigest(),
        "file_name": Path(uploaded.name.replace("\\", "/")).name[:200],
        "date_format": form.cleaned_data["date_format"],
        "duplicate_policy": form.cleaned_data["duplicate_policy"],
        "rule_version": result.summary["rule_version"],
        "mode": form.cleaned_data["mode"],
    }
    previous = request.session.get("pending_import")
    request.session["pending_import"] = metadata
    _discard_staging(previous, request.user.pk)
    return render(request, "imports.html", _context(request, form, result, metadata))


def _commit(request: HttpRequest) -> HttpResponse:
    """Archive and import the confirmed session preview exactly once."""
    allowed = {"action", "token", "csrfmiddlewaretoken", "confirm_replace"}
    if set(request.POST) - allowed or request.FILES:
        return error_response(request, "Unexpected confirmation fields.")
    pending = request.session.get("pending_import")
    try:
        _validate_upload_metadata(pending, request.user.pk, pending=True)
        submitted_token = request.POST.get("token", "")
        if (
            re.fullmatch(r"[0-9a-f]{64}", submitted_token) is None
            or not secrets.compare_digest(submitted_token, pending["token"])
        ):
            raise ValidationError(
                "This confirmation does not match your preview. Preview the CSV again."
            )
        content = _read_upload(pending, request.user.pk, pending=True)
        if pending["mode"] == "replace" and request.POST.get("confirm_replace") != "on":
            result = import_service().preview(
                content, pending["date_format"], pending["duplicate_policy"]
            )
            messages.error(request, "Select the replacement confirmation before importing.")
            return render(
                request,
                "imports.html",
                _context(request, preview=result, pending=pending),
                status=400,
            )
        # Files and SQL are separate resources. Archive first; remove this new copy
        # on an ordinary DB failure. A process crash can leave an orphan archive.
        archive_token = secrets.token_hex(32)
        archive = _private_path("raw", archive_token)
        _write_upload(archive, content)
        committed = False
        try:
            batch, result = import_service().commit(
                content,
                date_format=pending["date_format"],
                duplicate_policy=pending["duplicate_policy"],
                mode=pending["mode"],
                source_name=pending["file_name"],
                actor=request.user,
                operation_token=submitted_token,
                expected_revision=pending.get("dataset_revision"),
            )
            committed = True
        finally:
            if not committed:
                _remove_private_file(archive)
    except ImportUnavailableError as exc:
        return error_response(request, str(exc), 503)
    except ConflictError as exc:
        return error_response(request, str(exc), 409)
    except ApplicationError as exc:
        return error_response(request, str(exc))
    except (OSError, DatabaseError):
        return error_response(
            request,
            "The import could not complete. Check storage availability and retry.",
            503,
        )
    request.session["last_import"] = {**pending, "token": archive_token, "batch_id": batch.pk}
    request.session["last_summary"] = result.summary
    request.session.pop("pending_import", None)
    _discard_staging(pending, request.user.pk)
    messages.success(
        request,
        f"Imported {len(result.records)} records; {len(result.rejected)} rows rejected. "
        "Statistics now use the updated dataset.",
    )
    return redirect("imports")
