"""Exercise the demo's TLS and public assets without opening a listening socket."""

import os
import ssl
import threading
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from cryptography import x509
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, SimpleTestCase, override_settings

from backend.local_tls import CA_NAME, cert_directory, prepare_tls
from database.management.commands.runhttps import LocalAssets, SecureRequest, SecureServer


@override_settings(
    BASKET_HTTPS_LOCAL=True, DEBUG=False, SESSION_COOKIE_SECURE=True,
    CSRF_COOKIE_SECURE=True, SECURE_SSL_REDIRECT=True, SECURE_HSTS_SECONDS=3600,
    ALLOWED_HOSTS=["127.0.0.1", "localhost"],
)
class LocalTLSTests(SimpleTestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="basket-tls-")
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.ca = self.folder / "https" / CA_NAME
        self.cert = self.folder / "https" / "localhost.crt"
        self.key = self.folder / "https" / "localhost.key"
        self.enterContext(self.settings(STORAGE_DIR=self.folder))
        self.enterContext(patch.dict(os.environ, BASKET_TLS_DIR="", BASKET_TLS_CERT="", BASKET_TLS_KEY=""))

    def test_private_ca_is_reused_without_listening(self):
        output = StringIO()
        with patch.object(SecureServer, "__init__", side_effect=AssertionError("unexpected bind")):
            call_command("runhttps", prepare_only=True, stdout=output)
        files = {f.name: f.read_bytes() for f in self.ca.parent.iterdir()}
        self.assertEqual(set(files), {CA_NAME, "localhost.crt", "localhost.key"})
        context, fingerprint, local = prepare_tls()
        self.assertTrue(local)
        self.assertEqual(files, {f.name: f.read_bytes() for f in self.ca.parent.iterdir()})
        self.assertIn(fingerprint, output.getvalue())
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        ca = x509.load_pem_x509_certificate(files[CA_NAME])
        leaf = x509.load_pem_x509_certificate(files["localhost.crt"])
        ca.verify_directly_issued_by(ca)
        leaf.verify_directly_issued_by(ca)
        self.assertNotEqual(ca.public_key(), leaf.public_key())
        self.assertEqual(ca.extensions.get_extension_for_class(x509.BasicConstraints).value,
                         x509.BasicConstraints(ca=True, path_length=0))
        self.assertTrue(ca.extensions.get_extension_for_class(x509.NameConstraints).critical)
        self.assertFalse(leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        self.assertNotIn(b"PRIVATE KEY", files[CA_NAME] + files["localhost.crt"])
        self.assertIn(b"ENCRYPTED PRIVATE KEY", files["localhost.key"])
        self.assertNotIn("PRIVATE KEY", output.getvalue())

    @staticmethod
    def handshake(client, context, host):
        a, b = ssl.MemoryBIO(), ssl.MemoryBIO()
        browser = client.wrap_bio(a, b, server_hostname=host)
        server = context.wrap_bio(b, a, server_side=True)
        for _ in range(10):
            for side in (browser, server):
                try:
                    side.do_handshake()
                except ssl.SSLWantReadError:
                    pass
            if browser.version() and server.version():
                break
        return browser, server

    def test_memory_only_tls_handshake_trusts_ca_on_both_names(self):
        context, _, _ = prepare_tls()
        # Load only the temporary CA into this isolated client.
        client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client.verify_flags |= ssl.VERIFY_X509_STRICT
        client.load_verify_locations(cafile=str(self.ca))
        for host in ("localhost", "127.0.0.1"):
            browser, server = self.handshake(client, context, host)
            self.assertIn(browser.version(), ("TLSv1.2", "TLSv1.3"))
            self.assertEqual(server.version(), browser.version())
            browser.write(b"local")
            self.assertEqual(server.read(5), b"local")
            server.write(b"confirmed")
            self.assertEqual(browser.read(9), b"confirmed")
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.handshake(client, context, "example.invalid")
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.handshake(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), context, "localhost")

    def test_other_ca_or_key_fails_and_no_files_are_replaced(self):
        prepare_tls()
        old = self.ca.read_bytes()
        other = self.folder / "other"
        with patch.dict(os.environ, BASKET_TLS_DIR=str(other)):
            self.assertEqual(cert_directory(), other)
            prepare_tls()
        self.ca.write_bytes((other / CA_NAME).read_bytes())
        with self.assertRaises(CommandError):
            prepare_tls()
        self.assertEqual(self.ca.read_bytes(), (other / CA_NAME).read_bytes())
        self.ca.write_bytes(old)
        self.key.write_bytes((other / "localhost.key").read_bytes())
        with self.assertRaises(CommandError):
            prepare_tls()
        self.assertEqual(self.key.read_bytes(), (other / "localhost.key").read_bytes())

    def test_missing_ca_is_not_silently_replaced(self):
        prepare_tls()
        blob = self.key.read_bytes()
        self.ca.unlink()
        with self.assertRaisesMessage(CommandError, "Incomplete"):
            prepare_tls()
        self.assertFalse(self.ca.exists())
        self.assertEqual(blob, self.key.read_bytes())

    def test_different_signing_secret_does_not_replace_identity(self):
        prepare_tls()
        blob = self.key.read_bytes()
        with self.settings(SECRET_KEY="different-local-test-key"), self.assertRaises(CommandError):
            prepare_tls()
        self.assertEqual(blob, self.key.read_bytes())

    def test_expired_certificate_is_rejected(self):
        prepare_tls()
        with patch("backend.local_tls.datetime") as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(days=370)
            with self.assertRaisesMessage(CommandError, "not valid now"):
                prepare_tls()

    def test_configured_pair_is_used_and_partial_material_never_regenerated(self):
        _, expected, _ = prepare_tls()
        with patch.dict(os.environ, BASKET_TLS_CERT=str(self.cert)):
            with self.assertRaisesMessage(CommandError, "together"):
                prepare_tls()
        # Use the temporary key only as input material to simulate user-provided PEMs.
        from backend.local_tls import _identity
        password = _identity()[2].decode("ascii")
        with patch.dict(os.environ, BASKET_TLS_CERT=str(self.cert), BASKET_TLS_KEY=str(self.key),
                        BASKET_TLS_KEY_PASSWORD=password):
            _, fingerprint, generated = prepare_tls()
            self.assertFalse(generated)
            self.assertEqual(expected, fingerprint)
        self.key.unlink()
        with self.assertRaisesMessage(CommandError, "Incomplete"):
            prepare_tls()

    def test_insecure_profile_or_invalid_port_rejected(self):
        with self.settings(BASKET_HTTPS_LOCAL=False), self.assertRaises(CommandError):
            call_command("runhttps", prepare_only=True)
        with self.settings(SESSION_COOKIE_SECURE=False), self.assertRaises(CommandError):
            call_command("runhttps", prepare_only=True)
        with self.assertRaises(CommandError):
            call_command("runhttps", port=65536, prepare_only=True)
        self.assertFalse(self.cert.exists())

    def test_static_assets_only_and_hsts_under_https(self):
        handler = LocalAssets(Mock())
        factory = RequestFactory(HTTP_HOST="localhost")
        response = handler.get_response(factory.get("/static/css/app.css", secure=True))
        try:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Strict-Transport-Security"], "max-age=3600")
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")
        finally:
            response.close()
        for path in ("/static/../manage.py", "/static/storage/logs/application.log", "/static/"):
            self.assertEqual(handler.get_response(factory.get(path, secure=True)).status_code, 404)
        self.assertEqual(handler.get_response(factory.post("/static/css/app.css", secure=True)).status_code, 405)
        wrong_host = factory.get("/static/css/app.css", secure=True, HTTP_HOST="invalid.example")
        self.assertEqual(handler.get_response(wrong_host).status_code, 400)

    def test_https_scheme_is_set_by_server(self):
        request = object.__new__(SecureRequest)
        with patch("django.core.servers.basehttp.WSGIRequestHandler.get_environ", return_value={}):
            self.assertEqual(request.get_environ()["HTTPS"], "on")

    def test_over_capacity_connection_does_not_start_another_worker(self):
        server = object.__new__(SecureServer)
        server.slots = threading.BoundedSemaphore(1)
        server.slots.acquire()
        connection = Mock()
        server.process_request(connection, ("127.0.0.1", 0))
        connection.close.assert_called_once()
