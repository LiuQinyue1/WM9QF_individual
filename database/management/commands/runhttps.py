"""Loopback-only TLS development server with a bounded number of client threads."""

import errno
import logging
import os
import socket
import ssl
import subprocess
import tempfile
import threading
from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.staticfiles.handlers import StaticFilesHandler
from django.core.exceptions import DisallowedHost
from django.core.handlers.wsgi import WSGIHandler
from django.core.management.base import BaseCommand, CommandError
from django.core.servers.basehttp import (
    ThreadedWSGIServer,
    WSGIRequestHandler,
    get_internal_wsgi_application,
)
from django.http import HttpRequest, HttpResponse
from django.middleware.security import SecurityMiddleware

from backend.local_tls import CA_NAME, LOOPBACK, cert_directory, prepare_tls

logger = logging.getLogger("basket.tls")


class LocalAssets(StaticFilesHandler):
    """Keep only the project's public asset directory available under DEBUG=False."""

    def __init__(self, application: WSGIHandler) -> None:
        """Wrap the application and locate the public asset directory."""
        super().__init__(application)
        self.assets = Path(settings.BASE_DIR, "frontend", "static").resolve()
        self.secure_response = SecurityMiddleware(super().get_response)

    def get_response(self, request: HttpRequest) -> HttpResponse:
        """Reject disallowed hosts and add the security headers."""
        try:
            request.get_host()
            return self.secure_response(request)
        except DisallowedHost:
            return HttpResponse(status=400)

    def serve(self, request: HttpRequest) -> HttpResponse:
        """Serve one existing file from the asset directory, or refuse."""
        if request.method not in {"GET", "HEAD"}:
            return HttpResponse(status=405, headers={"Allow": "GET, HEAD"})
        name = self.file_path(request.path).replace("\\", "/")
        if ":" in name or "\0" in name or any(p in {"", ".", ".."} for p in name.split("/")):
            return HttpResponse(status=404)
        try:
            target = (self.assets / name).resolve(strict=True)
        except (OSError, ValueError, RuntimeError):
            return HttpResponse(status=404)
        if not target.is_relative_to(self.assets) or not target.is_file():
            return HttpResponse(status=404)
        return super().serve(request)


class SecureRequest(WSGIRequestHandler):
    """Mark every request as HTTPS and keep query strings off the terminal."""

    def get_environ(self) -> dict:
        """Set the HTTPS flag from the socket, never from a client header."""
        env = super().get_environ()
        # wsgiref builds wsgi.url_scheme from HTTPS; a client header cannot set this.
        env["HTTPS"] = "on"
        return env

    def log_message(self, format: str, *args: object) -> None:
        """Leave request logging to the redacting middleware."""
        # WebSafetyMiddleware logs redacted paths. Do not echo query strings to the terminal.
        pass


class SecureServer(ThreadedWSGIServer):
    """Limit work before the TLS handshake. A stalled peer cannot block accept()."""

    def __init__(self, port: int, context: ssl.SSLContext) -> None:
        """Bind the loopback port and allow sixteen concurrent clients."""
        self.context = context
        self.slots = threading.BoundedSemaphore(16)
        super().__init__((LOOPBACK, port), SecureRequest, allow_reuse_address=False)

    def process_request(self, request: socket.socket, client_address: tuple) -> None:
        """Take a client slot or close the connection at once."""
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request: socket.socket, client_address: tuple) -> None:
        """Release the client slot when the request thread ends."""
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def finish_request(self, request: socket.socket, client_address: tuple) -> None:
        """Complete the TLS handshake with timeouts, then serve the request."""
        request.settimeout(5)
        try:
            with self.context.wrap_socket(request, server_side=True) as secured:
                secured.settimeout(15)
                super().finish_request(secured, client_address)
        except (ssl.SSLError, socket.timeout, ConnectionError):
            # Certificates rejected by the client, idle peers and abandoned tabs.
            return


def offer_trust(ca_file: Path) -> None:
    """Install only this validated public certificate after local operator consent."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    if os.name != "nt":
        raise CommandError(
            "The trust option is for Windows. Import the printed local CA on your own system."
        )
    data = x509.load_pem_x509_certificate(ca_file.read_bytes())
    print("CA SHA-256:", data.fingerprint(hashes.SHA256()).hex(":"))
    print("Only trust this CA if it was generated by your own copy of BasketLab.")
    answer = input("Type TRUST to trust this CA for the current Windows user, or Enter to skip: ")
    if answer.strip() != "TRUST":
        return
    certutil = Path(os.environ["SystemRoot"]) / "System32" / "certutil.exe"
    with tempfile.TemporaryDirectory(prefix="basket-ca-") as directory:
        target = Path(directory) / "local.cer"
        target.write_bytes(data.public_bytes(serialization.Encoding.DER))
        result = subprocess.run([str(certutil), "-user", "-addstore", "Root", str(target)])
        if result.returncode:
            raise CommandError("Could not add the local certificate for the current user.")
    print(
        "To remove this certificate: certutil -user -delstore Root",
        data.fingerprint(hashes.SHA1()).hex(),
    )


class Command(BaseCommand):
    """Serve the site over local HTTPS on a loopback port."""

    help = "Serve the Django UI, static files and application endpoints over local HTTPS."
    requires_system_checks = []

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare the port, trust and prepare-only options."""
        parser.add_argument(
            "--port", type=int, help="Set an exact port. Default: 8766, 8767, or a free port."
        )
        parser.add_argument(
            "--trust",
            action="store_true",
            help="Offer to trust the verified local CA for this Windows user.",
        )
        parser.add_argument(
            "--prepare-only",
            action="store_true",
            help="Create or verify local certificates and exit.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Check settings, certificates and migrations, then serve until stopped."""
        if not (
            getattr(settings, "BASKET_HTTPS_LOCAL", False) and not settings.DEBUG
            and settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
            and settings.SECURE_SSL_REDIRECT and not settings.PRODUCTION
        ):
            raise CommandError("Run python manage.py runhttps using local development settings.")
        port = options["port"]
        if port is not None and not 1 <= port <= 65535:
            raise CommandError("Port must be between 1 and 65535.")
        context, fingerprint, local = prepare_tls()
        self.stdout.write(f"TLS certificate SHA-256: {fingerprint}")
        if local:
            ca_path = cert_directory() / CA_NAME
            self.stdout.write(f"Local CA: {ca_path}")
            if options["trust"]:
                offer_trust(ca_path)
        elif options["trust"]:
            raise CommandError("The trust option only handles a locally generated CA.")
        if options["prepare_only"]:
            return

        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        if not Path(settings.DATABASES["default"]["NAME"]).is_file():
            raise CommandError(
                "Database missing. Check the project location "
                "or run python manage.py migrate for a new site."
            )
        self.check()
        executor = MigrationExecutor(connection)
        if executor.migration_plan(executor.loader.graph.leaf_nodes()):
            raise CommandError(
                "Pending migrations. Run python manage.py migrate before starting the server."
            )
        connection.close()
        app = LocalAssets(get_internal_wsgi_application())
        for candidate in ((port,) if port is not None else (8766, 8767, 0)):
            try:
                server = SecureServer(candidate, context)
            except OSError as exc:
                if (port is not None or not candidate or
                        exc.errno not in (errno.EACCES, errno.EADDRINUSE, 10013, 10048)):
                    raise CommandError(f"Unable to bind {LOOPBACK}:{candidate}: {exc}") from exc
                self.stdout.write(f"Port {candidate} unavailable. Trying the next local port.")
                continue
            with server:
                server.set_app(app)
                actual = server.server_port
                self.stdout.write(f"BasketLab HTTPS: https://{LOOPBACK}:{actual}/")
                self.stdout.write("Sign in with your username and password. Stop with Ctrl+C.")
                self.stdout.flush()
                logger.info("local_https_start port=%d", actual)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    self.stdout.write("BasketLab stopped.")
                finally:
                    logger.info("local_https_stop port=%d", actual)
            return
