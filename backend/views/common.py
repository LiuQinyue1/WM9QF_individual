"""Shared filter decoding and honest limits for complete-basket analyses."""

from collections.abc import Iterable
from urllib.parse import urlencode

from django.core.exceptions import SuspiciousOperation
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from backend.bootstrap import repository
from backend.config import limit
from backend.contracts import RecordReader
from backend.domain import BasketRecord, FilterCriteria
from backend.forms import FilterForm
from frontend.charts import VisualisationService

# All views share one stateless renderer for the same cached chart format.
render_chart = VisualisationService().render


def filters_from_request(
    request: HttpRequest, extra: Iterable[str] = ()
) -> tuple[FilterForm, FilterCriteria | None, str]:
    """Reject ambiguous parameters and return validated filters with their query."""
    names = FilterForm.base_fields.keys()
    if set(request.GET) - names - set(extra):
        raise SuspiciousOperation("Unknown query parameter.")
    if any(len(request.GET.getlist(name)) != 1 for name in request.GET):
        raise SuspiciousOperation("Repeated query parameters.")
    form = FilterForm({name: request.GET.get(name, "") for name in names})
    criteria = form.criteria() if form.is_valid() else None
    query = urlencode({name: request.GET[name] for name in names if request.GET.get(name)})
    return form, criteria, query


def analysis_records(
    criteria: FilterCriteria, *, reader: RecordReader | None = None
) -> list[BasketRecord]:
    """Load all matching records or reject a selection above the analysis budget."""
    if reader is None:
        reader = repository()
    return reader.all_records(criteria, max_records=limit("analysis_rows"))


def error_response(request: HttpRequest, message: str, status: int = 400) -> HttpResponse:
    """Render a consistent error page without exposing internal exception details."""
    return render(
        request,
        "error.html",
        {"title": "Unable to complete this request", "message": message},
        status=status,
    )
