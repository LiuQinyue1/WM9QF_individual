"""Local process request limits, security headers, and redacted access logs."""

import hashlib
import logging
import time
import uuid
from collections.abc import Callable

from django.conf import settings
from django.core.cache import cache
from django.http import HttpRequest, HttpResponse

from backend.config import limit
from backend.uploads import UploadStorageError

logger = logging.getLogger("basket.access")


class UploadLimitMiddleware:
    """Reject oversized declared bodies before sessions, CSRF, or multipart parsing."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Store the next middleware or request handler."""
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Reject invalid or oversized declared request bodies."""
        try:
            size = int(request.META.get("CONTENT_LENGTH") or 0)
        except (TypeError, ValueError):
            return HttpResponse("Invalid content length.", status=400)
        if size < 0:
            return HttpResponse("Invalid content length.", status=400)
        if size > limit("upload_bytes") + 65536:
            return HttpResponse("Request body exceeds the upload limit.", status=413)
        return self.get_response(request)

    def process_view(
        self,
        request: HttpRequest,
        view_func: Callable[..., HttpResponse],
        view_args: tuple,
        view_kwargs: dict,
    ) -> HttpResponse | None:
        """Catch storage failures while parsing, before CSRF accesses POST data."""
        if request.method == "POST" and request.content_type == "multipart/form-data":
            try:
                request.POST
            except UploadStorageError:
                response = HttpResponse(
                    "Upload storage is temporarily unavailable. Please retry the upload shortly.",
                    status=503, content_type="text/plain; charset=utf-8",
                )
                response["Retry-After"] = "60"
                response["Cache-Control"] = "no-store"
                return response
        return None


class WebSafetyMiddleware:
    """Apply request limits, response headers, and redacted access logging."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Store the next middleware or request handler."""
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Limit sensitive endpoints and annotate their responses."""
        started = time.monotonic()
        request.request_id = uuid.uuid4().hex
        bucket = None
        if request.path == "/accounts/login/" and request.method == "POST":
            bucket = "login"
        elif request.path == "/imports/" and request.method == "POST":
            bucket = "import"
        elif request.path.startswith("/charts/"):
            bucket = "chart"
        elif request.path == "/analytics/":
            bucket = "analysis"
        elif request.path == "/queries/":
            bucket = "report"
        elif request.path.startswith("/exports/"):
            bucket = "export"
        blocked = False
        if bucket and not settings.SECURE_SITE:  # Secure profiles use the shared TrafficGuard.
            # REMOTE_ADDR only: do not trust arbitrary forwarded headers.
            address = hashlib.sha256(request.META.get("REMOTE_ADDR", "local").encode()).hexdigest()
            key = f"rate:{bucket}:{address}:{int(time.time() // 60)}"
            cache.add(key, 0, timeout=65)
            try:
                count = cache.incr(key)
            except ValueError:
                cache.set(key, 1, timeout=65)
                count = 1
            blocked = count > settings.RATE_LIMITS.get(bucket, 60)
        if blocked:
            response = HttpResponse(
                "Too many requests. Please wait one minute and retry.",
                status=429,
                content_type="text/plain; charset=utf-8",
            )
            response["Retry-After"] = "60"
        else:
            response = self.get_response(request)
        response.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
            "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; "
            "form-action 'self'; frame-ancestors 'none'",
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["X-Frame-Options"] = "DENY"
        response["Referrer-Policy"] = "same-origin"
        response["X-Request-ID"] = request.request_id
        if request.user.is_authenticated or request.path.startswith("/accounts/"):
            response["Cache-Control"] = "no-store"
        if request.path == "/accounts/session/" and response.status_code == 200:
            return response  # Do not fill the audit trail with healthy heartbeat traffic.
        logger.info(
            "request id=%s method=%s path=%r status=%s duration_ms=%.1f actor=%s",
            request.request_id,
            request.method,
            request.path,
            response.status_code,
            (time.monotonic() - started) * 1000,
            getattr(request.user, "pk", None),
        )
        return response
