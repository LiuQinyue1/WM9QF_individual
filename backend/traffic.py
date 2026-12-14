"""Single-host request budgets shared by WSGI workers, independent of business data.

Run after trusted address handling and before parsing uploads or reading sessions.
Only opaque per-IP counters, route categories and short leases enter the ledger.
Use a private, local storage directory shared by this site's workers, not a network
filesystem. The gateway is responsible for network-level limits.
"""

import hashlib
import hmac
import ipaddress
import logging
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest, HttpResponse

logger = logging.getLogger("basket.traffic")

# Successful admissions per fixed minute: (one address, all addresses).
PRODUCTION_LIMITS = {
    "dynamic": (180, 600),
    "login": (10, 60),
    "heartbeat": (60, 360),
    "import": (10, 30),
    "report": (30, 120),
    "export": (20, 60),
    "analysis": (60, 180),
    "chart": (120, 360),
}

def local_limits(rates: Mapping[str, int]) -> dict[str, tuple[int, int]]:
    """Use local per-address rates while retaining the site-wide ceilings."""
    result = {}
    for name, (default, site) in PRODUCTION_LIMITS.items():
        count = rates.get(name, default)
        if type(count) is not int or not 0 < count <= site:
            raise ValueError(f"rate_limits.{name} must be between 1 and {site}.")
        result[name] = (count, site)
    return result


LIMITS = PRODUCTION_LIMITS if settings.PRODUCTION else local_limits(settings.RATE_LIMITS)
HEAVY = {"report", "export", "import", "analysis", "chart"}
MAX_HEAVY = 8
MAX_IMPORTS = 2
LEASE_SECONDS = 300
LOCK_TIMEOUT = 0.1


def _category(request: HttpRequest) -> str | None:
    """Return the budget category for a request, or None for exempt paths."""
    path = request.path_info
    if request.method in {"GET", "HEAD"} and (path.startswith("/static/") or path == "/health/"):
        return None
    if path == "/accounts/session/":
        return "heartbeat"
    if request.method == "POST":
        category = {
            "/accounts/login/": "login",
            "/imports/": "import",
        }.get(path)
        if category:
            return category
    if path.startswith("/exports/"):
        return "export"
    if path.startswith("/charts/"):
        return "chart"
    return {"/analytics/": "analysis", "/queries/": "report"}.get(path, "dynamic")


def _address_key(request: HttpRequest) -> bytes:
    """Return an opaque keyed digest of the client address."""
    # Only an explicitly configured, trusted upstream may normalize REMOTE_ADDR.
    try:
        address = ipaddress.ip_address(request.META.get("REMOTE_ADDR"))
        packed = (getattr(address, "ipv4_mapped", None) or address).packed
    except ValueError:
        packed = b"unknown"
    return hmac.new(
        settings.SECRET_KEY.encode(), b"basket-traffic-v1:" + packed, hashlib.sha256
    ).digest()


def _ledger() -> sqlite3.Connection:
    """Open the shared counter database, creating it privately if needed."""
    directory = Path(settings.STORAGE_DIR) / "traffic"
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / "limits.sqlite3"
    if directory.is_symlink() or path.is_symlink():
        raise OSError("Unexpected traffic storage link.")
    if not path.exists():
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        except FileExistsError:
            pass  # Another worker initialized it first.
    return sqlite3.connect(path, timeout=LOCK_TIMEOUT, isolation_level=None)


def _admit(category: str, key: bytes, ticket: str) -> tuple[int, int] | None:
    """Atomically check and reserve all quotas. Returning early rolls back on close."""
    with closing(_ledger()) as db:
        db.execute("BEGIN IMMEDIATE")
        now = int(time.time())
        minute = now // 60
        db.execute(
            "CREATE TABLE IF NOT EXISTS counts (minute INTEGER, category TEXT, address BLOB,"
            " hits INTEGER, PRIMARY KEY (minute, category, address))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS leases "
            "(ticket TEXT PRIMARY KEY, category TEXT, expires INTEGER)"
        )
        categories = ("dynamic", category) if category != "dynamic" else ("dynamic",)
        rows = []
        for name in categories:
            for address, cap in zip((key, b""), LIMITS[name], strict=True):
                params = (minute, name, address)
                count = db.execute(
                    "SELECT hits FROM counts WHERE minute=? AND category=? AND address=?", params
                ).fetchone()
                if count and count[0] >= cap:
                    return 429, 60 - now % 60
                rows.append(params)
        if category in HEAVY:
            db.execute("DELETE FROM leases WHERE expires <= ?", (now,))
            total, imports = db.execute(
                "SELECT COUNT(*), COUNT(CASE WHEN category='import' THEN 1 END) FROM leases"
            ).fetchone()
            if total >= MAX_HEAVY or (category == "import" and imports >= MAX_IMPORTS):
                return 503, 2
            db.execute(
                "INSERT INTO leases VALUES (?, ?, ?)", (ticket, category, now + LEASE_SECONDS)
            )
        db.execute(
            "DELETE FROM counts WHERE rowid IN "
            "(SELECT rowid FROM counts WHERE minute < ? LIMIT 32)",
            (minute,),
        )
        db.executemany(
            "INSERT INTO counts VALUES (?, ?, ?, 1) ON CONFLICT(minute, category, address) "
            "DO UPDATE SET hits=hits + 1", rows,
        )
        db.commit()
    return None


class TrafficGuard:
    """Bound admitted dynamic requests, reject overload early and release handler slots."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        """Store the next handler and prepare the log throttle."""
        self.get_response = get_response
        self._notice_lock = threading.Lock()
        self._last_notice = {}

    def _notice(self, category: str, reason: str, ticket: str) -> None:
        """Log a refusal at most once a minute per category and reason."""
        # Bound log volume; keys are internal names, never user input.
        now = time.monotonic()
        with self._notice_lock:
            key = (category, reason)
            if now - self._last_notice.get(key, -60) < 60:
                return
            self._last_notice[key] = now
        logger.warning("traffic id=%s route=%s event=%s", ticket, category, reason)

    def __call__(self, request: HttpRequest) -> HttpResponse:
        """Admit the request within its budgets or return an early refusal."""
        category = _category(request)
        if category is None:
            return self.get_response(request)
        ticket = uuid.uuid4().hex
        try:
            refusal = _admit(category, _address_key(request), ticket)
            reason = "rate" if refusal and refusal[0] == 429 else "capacity"
        except (OSError, sqlite3.Error):
            refusal, reason = (503, 2), "ledger_unavailable"
        if refusal:
            status, retry = refusal
            self._notice(category, reason, ticket)
            return HttpResponse(
                "Too many requests. Retry later." if status == 429 else "Server busy. Retry later.",
                status=status,
                content_type="text/plain; charset=utf-8",
                headers={
                    "Retry-After": str(retry),
                    "Cache-Control": "no-store",
                    "X-Request-ID": ticket,
                    "X-Frame-Options": "DENY",
                    "X-Content-Type-Options": "nosniff",
                    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
                },
            )
        try:
            return self.get_response(request)
        finally:
            if category in HEAVY:
                try:
                    with closing(_ledger()) as db:
                        db.execute("DELETE FROM leases WHERE ticket=?", (ticket,))
                except (OSError, sqlite3.Error):
                    # A failed release must not replace a successful import response.
                    self._notice(category, "lease_release_delayed", ticket)
