"""Named same-origin web endpoints; private storage is never served."""

from django.contrib.auth import views as auth_views
from django.http import HttpRequest, HttpResponse
from django.urls import path
from django.views.generic import RedirectView

from backend.session_guard import session_status
from backend.views import analytics, imports, records, reports
from backend.views.common import error_response

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="analytics", permanent=False)),
    path("accounts/login/", auth_views.LoginView.as_view(), name="login"),
    path("accounts/session/", session_status, name="session_status"),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("analytics/", analytics.analytics, name="analytics"),
    path("imports/", imports.imports, name="imports"),
    path("records/", records.records, name="records"),
    path("records/add/", records.record_add, name="record_add"),
    path("records/<int:pk>/edit/", records.record_edit, name="record_edit"),
    path("records/<int:pk>/delete/", records.record_delete, name="record_delete"),
    path("queries/", reports.queries, name="queries"),
    path("charts/<str:kind>.svg", reports.chart, name="chart"),
    path("exports/records/", reports.export_records, name="export_records"),
    path("exports/members/", reports.export_members, name="export_members"),
    path("exports/summary/", reports.export_summary, name="export_summary"),
    path("exports/rejected/", reports.export_rejected, name="export_rejected"),
]


def handler400(request: HttpRequest, exception: Exception) -> HttpResponse:
    """Render the bad-request response."""
    return error_response(request, "Invalid request.", 400)


def handler403(request: HttpRequest, exception: Exception) -> HttpResponse:
    """Render the permission-denied response."""
    return error_response(request, "Your account does not have permission for this action.", 403)


def handler404(request: HttpRequest, exception: Exception) -> HttpResponse:
    """Render the missing-page or missing-record response."""
    return error_response(request, "The requested page or record was not found.", 404)


def handler500(request: HttpRequest) -> HttpResponse:
    """Render the generic server-error response."""
    return error_response(
        request,
        "An unexpected error occurred. Contact the application operator.",
        500,
    )
