"""Regression checks for limits applied before temporary-file creation."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.files.uploadhandler import StopUpload
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings

from backend.middleware import UploadLimitMiddleware
from backend.uploads import BoundedUploadHandler
from database.models import AuditEvent, BasketItem, ImportBatch, ImportOperation


class UploadLimitTests(SimpleTestCase):
    def test_declared_oversize_never_reaches_application(self):
        downstream = Mock()
        middleware = UploadLimitMiddleware(downstream)
        request = RequestFactory().post("/imports/", data=b"", content_type="text/plain")
        request.META["CONTENT_LENGTH"] = str(11 * 1024 * 1024)
        self.assertEqual(middleware(request).status_code, 413)
        downstream.assert_not_called()

    def test_streamed_bytes_have_an_independent_cumulative_limit(self):
        handler = BoundedUploadHandler()
        with patch("backend.uploads.limit", return_value=8):
            self.assertEqual(handler.receive_data_chunk(b"12345", 0), b"12345")
            with self.assertRaises(StopUpload) as caught:
                handler.receive_data_chunk(b"6789", 5)
        self.assertTrue(caught.exception.connection_reset)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class TemporaryUploadFailureTests(TestCase):
    # Exercise the real multipart disk path, above the default 1 MiB memory threshold.
    CSV = b"Member_number,Date,itemDescription\n" + (b"1001,01-01-2015," + b"m" * 180 + b"\n") * 6000

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        directory = TemporaryDirectory(prefix="basket-multipart-")
        self.addCleanup(directory.cleanup)
        self.storage = Path(directory.name)
        (self.storage / "staging").mkdir()
        setting = override_settings(
            STORAGE_DIR=self.storage, FILE_UPLOAD_TEMP_DIR=str(self.storage / "staging"),
            FILE_UPLOAD_MAX_MEMORY_SIZE=1024 * 1024,
        )
        setting.enable()
        self.addCleanup(setting.disable)
        self.client = Client(enforce_csrf_checks=True)
        actor = get_user_model().objects.create_superuser("multipart", password="test-password")
        self.client.force_login(actor)
        self.assertEqual(self.client.get("/imports/").status_code, 200)

    def preview(self, *, csrf=True):
        data = {
            "action": "preview", "file": SimpleUploadedFile("large.csv", self.CSV),
            "date_format": "%d-%m-%Y", "duplicate_policy": "preserve", "mode": "append",
        }
        if csrf:
            data["csrfmiddlewaretoken"] = self.client.cookies["csrftoken"].value
        return self.client.post("/imports/", data)

    def assert_failed_safely(self, response):
        self.assertContains(response, "retry", status_code=503)
        self.assertEqual(response["Retry-After"], "60")
        self.assertNotIn("pending_import", self.client.session)
        for model in (BasketItem, ImportBatch, ImportOperation, AuditEvent):
            self.assertFalse(model.objects.exists())
        self.assertFalse(list((self.storage / "staging").iterdir()))
        recovered = self.preview()
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.context["preview"].summary["accepted_rows"], 6000)
        self.assertFalse(BasketItem.objects.exists())

    def test_tempfile_creation_oserror_returns_retryable_response(self):
        with patch("django.core.files.uploadedfile.tempfile.NamedTemporaryFile", side_effect=OSError("disk unavailable")):
            response = self.preview()
        self.assert_failed_safely(response)

    def file_failure(self, operation):
        from django.core.files.uploadhandler import TemporaryUploadedFile

        class FailingStream:
            def __init__(self, stream):
                self.stream = stream

            def __getattr__(self, name):
                return getattr(self.stream, name)

            def write(self, content):
                if operation == "write":
                    self.stream.write(content[:16])
                    self.stream.flush()
                    raise OSError("disk write failed")
                return self.stream.write(content)

            def seek(self, *args):
                if operation == "seek":
                    raise OSError("disk seek failed")
                return self.stream.seek(*args)

        def create(*args, **kwargs):
            upload = TemporaryUploadedFile(*args, **kwargs)
            upload.file = FailingStream(upload.file)
            return upload

        return patch("django.core.files.uploadhandler.TemporaryUploadedFile", side_effect=create)

    def test_midstream_write_oserror_removes_partial_tempfile(self):
        with self.file_failure("write"):
            response = self.preview()
        self.assert_failed_safely(response)

    def test_completion_seek_oserror_removes_tempfile(self):
        with self.file_failure("seek"):
            response = self.preview()
        self.assert_failed_safely(response)

    def test_upload_handler_programming_errors_are_not_hidden(self):
        with patch("django.core.files.uploadedfile.tempfile.NamedTemporaryFile", side_effect=RuntimeError("programming bug")):
            with self.assertRaisesRegex(RuntimeError, "programming bug"):
                self.preview()

    def test_successful_multipart_parsing_still_requires_csrf(self):
        self.assertEqual(self.preview(csrf=False).status_code, 403)
        self.assertFalse(BasketItem.objects.exists())
