"""Allowlisted SQL reports, charts and audited downloads for authorised accounts."""

from collections.abc import Iterable

from django.core.exceptions import SuspiciousOperation
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_http_methods

from backend.activity_logger import record_activity
from backend.bootstrap import repository
from backend.config import limit
from backend.exceptions import ApplicationError, ConflictError, ImportUnavailableError, ResourceLimitError
from backend.forms import QueryForm
from backend.permissions import require_action
from backend.services.analysis_reuse import CHART_KINDS, chart_svg, summary_analysis
from data_processing.exporter import ReportExporter
from database.queries import run_query

from .common import analysis_records, error_response, filters_from_request, render_chart


def _strict_query(request: HttpRequest, allowed: Iterable[str]) -> None:
    """Accept only the endpoint's explicit, unambiguous query parameters."""
    if set(request.GET) - set(allowed):
        raise SuspiciousOperation("Unknown query parameter.")
    if any(len(request.GET.getlist(name)) != 1 for name in request.GET):
        raise SuspiciousOperation("Repeated query parameters.")


def _download(
    request: HttpRequest, payload: str | bytes, filename: str, action: str, **details: object
) -> HttpResponse:
    """Create a private CSV response and record non-sensitive export metadata."""
    response = HttpResponse(payload, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response["Cache-Control"] = "no-store"
    record_activity(request.user, action, **details)
    return response


@require_action("view")
@require_http_methods(["GET"])
def queries(request: HttpRequest) -> HttpResponse:
    """Display an allowlisted SQL report with validated bound parameters."""
    _strict_query(request, QueryForm.base_fields)
    data = request.GET if request.GET else {"query_name": "overview", "limit": limit("query_rows")}
    form = QueryForm(data)
    if not form.is_valid():
        return render(request, "queries.html", {"form": form}, status=400)
    try:
        result = run_query(
            form.cleaned_data["query_name"],
            form.criteria(),
            limit=form.cleaned_data["limit"] or limit("query_rows"),
        )
    except ApplicationError as exc:
        form.add_error(None, str(exc))
        return render(request, "queries.html", {"form": form}, status=400)
    return render(request, "queries.html", {"form": form, "result": result})


@require_action("view")
@require_http_methods(["GET"])
def chart(request: HttpRequest, kind: str) -> HttpResponse:
    """Render a standalone SVG from all records in the requested scope."""
    form, criteria, _ = filters_from_request(request, extra=("version",))
    if criteria is None:
        return error_response(request, "The chart filters are invalid.")
    if kind not in CHART_KINDS:
        return error_response(request, "Unknown chart.", status=404)
    try:
        payload = chart_svg(
            criteria, kind, analysis_records, render_chart,
            expected_version=request.GET.get("version"),
        )
    except ConflictError as exc:
        return error_response(request, str(exc), status=409)
    except ResourceLimitError as exc:
        return error_response(request, str(exc), status=413)
    except ApplicationError as exc:
        return error_response(request, str(exc))
    response = HttpResponse(payload, content_type="image/svg+xml; charset=utf-8")
    response["Cache-Control"] = "no-store"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_action("export")
@require_http_methods(["GET"])
def export_records(request: HttpRequest) -> HttpResponse:
    """Export complete matching baskets in raw or spreadsheet viewing mode."""
    form, criteria, _ = filters_from_request(request, extra=("mode",))
    mode = request.GET.get("mode", "spreadsheet")
    if criteria is None or mode not in {"raw", "spreadsheet"}:
        return error_response(request, "Choose valid filters and a raw or spreadsheet export mode.")
    try:
        records = analysis_records(criteria)
    except ResourceLimitError as exc:
        return error_response(request, str(exc), status=413)
    payload = ReportExporter().records_csv(records, spreadsheet_safe=mode == "spreadsheet")
    return _download(
        request, payload, "basket-records.csv", "records_exported", rows=len(records), mode=mode
    )


@require_action("export")
@require_http_methods(["GET"])
def export_members(request: HttpRequest) -> HttpResponse:
    """Export every member matching the selection, including those beyond the SQL row cap."""
    _, criteria, _ = filters_from_request(request, extra=("mode",))
    mode = request.GET.get("mode", "spreadsheet")
    if criteria is None or mode not in {"raw", "spreadsheet"}:
        return error_response(request, "Choose valid filters and an export mode.")
    try:
        rows = repository().ranked_members(criteria, limit("analysis_rows"))
    except ResourceLimitError as exc:
        return error_response(request, str(exc), status=413)
    payload = ReportExporter().members_csv(rows, spreadsheet_safe=mode == "spreadsheet")
    return _download(
        request, payload, "member-activity.csv", "members_exported", rows=len(rows), mode=mode
    )


@require_action("export")
@require_http_methods(["GET"])
def export_summary(request: HttpRequest) -> HttpResponse:
    """Download scalar counts and basket size statistics for the selected scope."""
    form, criteria, _ = filters_from_request(request)
    if criteria is None:
        return error_response(request, "The summary filters are invalid.")
    try:
        analysis = summary_analysis(criteria, analysis_records, render_chart)
    except ResourceLimitError as exc:
        return error_response(request, str(exc), status=413)
    summary = dict(analysis["summary"])
    summary.update(
        {
            f"basket_distinct_items_{name}": value
            for name, value in analysis["size_statistics"].items()
        }
    )
    payload = ReportExporter().summary_csv(summary)
    return _download(
        request, payload, "basket-summary.csv", "summary_exported", metrics=len(summary)
    )


@require_action("export")
@require_http_methods(["GET"])
def export_rejected(request: HttpRequest) -> HttpResponse:
    """Download rejected source rows belonging to the current browser session."""
    _strict_query(request, ("source", "report"))
    from .imports import get_rejected_result

    try:
        result = get_rejected_result(request)
    except ImportUnavailableError as exc:
        return error_response(request, str(exc), 503)
    except ApplicationError as exc:
        return error_response(request, str(exc))
    if result is None:
        return error_response(
            request, "No rejected-row preview is available. Preview an import first."
        )
    payload = ReportExporter().rejected_csv(result.rejected)
    return _download(
        request, payload, "rejected-rows.csv", "rejected_rows_exported", rows=len(result.rejected)
    )
