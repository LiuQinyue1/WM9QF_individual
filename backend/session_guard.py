"""Limit signed-in sessions to one server launch and a fixed lifetime."""

import hashlib
import ipaddress
import logging
import secrets
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser

logger = logging.getLogger("basket.security")
EPOCH = "basket_launch"
STARTED = "basket_login_time"
PAGE = "basket_page"


def _boot_label() -> str:
    """Return a short label that identifies this server launch in logs."""
    # A short logging correlation label, not the session value itself.
    return hashlib.sha256(settings.BASKET_SESSION_EPOCH.encode()).hexdigest()[:12]


@receiver(user_logged_in, dispatch_uid="basket.session.login")
def session_started(
    sender: type, request: HttpRequest | None, user: "AbstractBaseUser", **kwargs: object
) -> None:
    """Bind a new session to this server launch and record the sign-in."""
    if request is None:
        return
    request.session[EPOCH] = settings.BASKET_SESSION_EPOCH
    request.session[STARTED] = int(time.time())
    # Per-login page marker, never accepted as a credential.
    request.session[PAGE] = secrets.token_hex(16)
    logger.info("security event=login_success actor=%s boot=%s", user.pk, _boot_label())


@receiver(user_logged_out, dispatch_uid="basket.session.logout")
def session_finished(
    sender: type, request: HttpRequest | None, user: "AbstractBaseUser | None", **kwargs: object
) -> None:
    """Record a sign-out."""
    logger.info("security event=logout actor=%s boot=%s", getattr(user, "pk", None), _boot_label())


@receiver(user_login_failed, dispatch_uid="basket.session.login_failed")
def login_failed(sender: str, **kwargs: object) -> None:
    """Record a failed sign-in without identifying details."""
    # Do not print identifiers, raw credentials or cookie values.
    logger.warning("security event=login_denied boot=%s", _boot_label())


class SessionGuard:
    """Sign out sessions that predate this launch or exceed their lifetime."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Store the next handler and record the server start."""
        self.get_response = get_response
        logger.info(
            "security event=server_start boot=%s secure=%s", _boot_label(), settings.SECURE_SITE
        )

    @staticmethod
    def _invalid_reason(request: HttpRequest) -> str | None:
        """Return why the session must end, or None if it is still valid."""
        if request.session.get(EPOCH) != settings.BASKET_SESSION_EPOCH:
            return "restart_or_legacy"
        start = request.session.get(STARTED)
        if type(start) is not int or not 0 <= time.time() - start < settings.SESSION_COOKIE_AGE:
            return "session_lifetime"
        if not request.session.get(PAGE):
            return "missing_page_marker"
        return None

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Revoke an invalid session before the request reaches a view."""
        if request.user.is_authenticated:
            reason = self._invalid_reason(request)
            if reason:
                logger.warning("security event=session_revoked reason=%s actor=%s boot=%s",
                               reason, request.user.pk, _boot_label())
                # Flush even pre-upgrade sessions with no epoch. Django then treats the
                # request as anonymous before reaching any view, download or mutation.
                logout(request)
        return self.get_response(request)


@require_GET
@never_cache
def session_status(request: HttpRequest) -> HttpResponse:
    """Return the page marker for a signed-in session, or 401."""
    if not request.user.is_authenticated:
        return HttpResponse(status=401)
    return JsonResponse({"page": request.session[PAGE]})


class TrustedGateway:
    """Opt-in for a same-host web server that overwrites both forwarding headers."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Store the next middleware or request handler."""
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Accept only loopback HTTPS traffic and restore the client address."""
        try:
            peer = ipaddress.ip_address(request.META.get("REMOTE_ADDR", ""))
            client = ipaddress.ip_address(request.META.get("HTTP_X_REAL_IP", ""))
        except ValueError:
            return HttpResponse(status=400)
        if not peer.is_loopback or request.META.get("HTTP_X_FORWARDED_PROTO") != "https":
            return HttpResponse(status=403)
        request.META["REMOTE_ADDR"] = str(client)
        return self.get_response(request)
