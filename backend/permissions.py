"""Permissions apply to server requests, including direct downloads."""

from collections.abc import Callable
from functools import wraps
from typing import TYPE_CHECKING, Any

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractUser, AnonymousUser

View = Callable[..., HttpResponse]


def may(user: "AbstractUser | AnonymousUser", action: str) -> bool:
    """Return whether an active user holds the permission for this action."""
    return user.is_authenticated and user.is_active and (
        user.is_superuser or user.has_perm(f"database.{action}_basketitem")
    )


def require_action(action: str) -> Callable[[View], View]:
    """Reject requests from users who lack the named permission."""
    def decorate(view: View) -> View:
        @login_required
        @wraps(view)
        def checked(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
            if not may(request.user, action):
                raise PermissionDenied("Your account does not have permission for this action.")
            return view(request, *args, **kwargs)
        return checked
    return decorate
