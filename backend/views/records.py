"""Authenticated record browsing and optimistic concurrency edit forms."""

from collections.abc import Callable

from django.contrib import messages
from django.core.paginator import EmptyPage, Paginator
from django.db.models import QuerySet
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from backend.bootstrap import basket_service, repository
from backend.config import limit
from backend.exceptions import ApplicationError, ValidationError
from backend.forms import DeleteForm, RecordForm
from backend.permissions import may, require_action
from data_processing.exporter import ReportExporter
from data_processing.validators import validate_csv_item, validate_csv_member

from .common import error_response, filters_from_request

# Bound retained keys per field, independently of the export limit. Overflow
# still goes through the original validator, but is not kept in memory.
_WARNING_CACHE_LIMIT = 8192


def _field_issues(
    cache: dict[str, tuple[str, ...]], validate: Callable[[str], object], value: str
) -> tuple[str, ...]:
    """Reuse valid and invalid results by the exact stored text for this scan."""
    if value in cache:
        return cache[value]
    try:
        validate(value)
    except ValidationError as exc:
        issues = (str(exc),)
    else:
        issues = ()
    if len(cache) < _WARNING_CACHE_LIMIT:
        cache[value] = issues
    return issues


def _export_checks(rows: QuerySet, row_count: int) -> dict:
    """Check compatibility and raw size in a single scan across all matching pages."""
    fields = rows.order_by().values_list("id", "transaction__member_id", "item__name")
    exporter = ReportExporter()
    raw_bytes = len(exporter.records_csv((), spreadsheet_safe=False))
    upload_cap = limit("upload_bytes")
    needs_transfer = row_count > limit("import_rows")
    # Different rules can give the same text two different outcomes.
    members, items = {}, {}
    count, examples = 0, []
    for pk, member, item in fields.iterator():
        if not needs_transfer:
            raw_bytes += exporter.raw_row_bytes(member, item)
            needs_transfer = raw_bytes > upload_cap
        problems = _field_issues(members, validate_csv_member, member) + _field_issues(
            items, validate_csv_item, item
        )
        if problems:
            count += 1
            if len(examples) < 3:
                examples.append((pk, " ".join(problems)))
    return {"count": count, "examples": examples, "needs_transfer": needs_transfer}


@require_action("view")
@require_http_methods(["GET"])
def records(request: HttpRequest) -> HttpResponse:
    """List a validated page of records from complete matching baskets."""
    form, criteria, query = filters_from_request(request, extra=("page",))
    if criteria is None:
        return render(
            request, "records.html",
            {"filter_form": form, "can_add": may(request.user, "add")}, status=400,
        )
    try:
        page_number = int(request.GET.get("page", "1"))
        if page_number < 1:
            raise ValueError
    except ValueError:
        return error_response(request, "Invalid page number.")
    paginator = Paginator(
        repository().queryset(criteria).order_by(
            "transaction__date", "transaction__member_id", "id"
        ),
        limit("page_size"),
    )
    try:
        page = paginator.page(page_number)
    except EmptyPage:
        raise Http404("Page not found.") from None
    can_export = may(request.user, "export") and paginator.count <= limit("analysis_rows")
    return render(
        request,
        "records.html",
        {
            "filter_form": form,
            "page_obj": page,
            "filter_query": query,
            "results_ready": True,
            "can_export": can_export,
            "export_checks": (
                _export_checks(paginator.object_list, paginator.count) if can_export else None
            ),
            "can_add": may(request.user, "add"),
            "can_edit": may(request.user, "change"),
            "can_delete": may(request.user, "delete"),
        },
    )


@require_action("add")
@require_http_methods(["GET", "POST"])
def record_add(request: HttpRequest) -> HttpResponse:
    """Display an empty record form or save a validated addition."""
    form = RecordForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            basket_service().add(form.record(), request.user)
        except ApplicationError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(
                request,
                "Record added. Statistics and recommendations use the updated dataset.",
            )
            return redirect("records")
    return render(request, "record_form.html", {"form": form, "editing": False})


@require_action("change")
@require_http_methods(["GET", "POST"])
def record_edit(request: HttpRequest, pk: int) -> HttpResponse:
    """Update an existing record only when the submitted version is current."""
    try:
        record = repository().get(pk)
    except ApplicationError:
        raise Http404("Record not found.") from None
    if record is None:
        raise Http404("Record not found.")
    form = RecordForm(
        request.POST if request.method == "POST" else None,
        initial={
            "member_number": record.member_number,
            "transaction_date": record.transaction_date,
            "item_description": record.item_description,
            "version": record.version,
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            basket_service().update(pk, form.record(), form.cleaned_data["version"], request.user)
        except ApplicationError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Record updated.")
            return redirect("records")
    return render(request, "record_form.html", {"form": form, "editing": True, "record": record})


@require_action("delete")
@require_http_methods(["GET", "POST"])
def record_delete(request: HttpRequest, pk: int) -> HttpResponse:
    """Confirm and delete an existing record without accepting stale versions."""
    try:
        record = repository().get(pk)
    except ApplicationError:
        raise Http404("Record not found.") from None
    if record is None:
        raise Http404("Record not found.")
    form = DeleteForm(
        request.POST if request.method == "POST" else None,
        initial={"version": record.version},
    )
    if request.method == "POST" and form.is_valid():
        try:
            basket_service().delete(pk, form.cleaned_data["version"], request.user)
        except ApplicationError as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "Record deleted; empty baskets are removed.")
            return redirect("records")
    return render(request, "record_confirm_delete.html", {"record": record, "form": form})
