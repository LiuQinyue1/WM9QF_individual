"""Recoverable upload/storage failures must leave imports safe to retry."""

from datetime import date
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import DatabaseError
from django.test import TestCase, override_settings

from backend.domain import BasketRecord
from database.basket_repository import BasketRepository
from database.models import AuditEvent, BasketItem, ImportBatch, ImportOperation
from tests.worker_fixtures import stop_test_worker


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ImportResilienceTests(TestCase):
    CSV = b"Member_number,Date,itemDescription\n1001,01-01-2015,milk\n"

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        directory = TemporaryDirectory(prefix="basket-resilience-")
        self.addCleanup(directory.cleanup)
        self.storage = Path(directory.name)
        for name in ("raw", "staging"):
            (self.storage / name).mkdir()
        setting = override_settings(STORAGE_DIR=self.storage)
        setting.enable()
        self.addCleanup(setting.disable)
        self.actor = get_user_model().objects.create_superuser("resilience", password="test-password")
        self.client.force_login(self.actor)

    def preview(self, content=None, *, mode="append"):
        return self.client.post("/imports/", {
            "action": "preview",
            "file": SimpleUploadedFile("groceries.csv", self.CSV if content is None else content),
            "date_format": "%d-%m-%Y", "duplicate_policy": "preserve", "mode": mode,
        })

    def commit(self):
        pending = self.client.session["pending_import"]
        return self.client.post("/imports/", {
            "action": "commit", "token": pending["token"], "confirm_replace": "on",
        })

    def assert_no_import(self):
        self.assertFalse(ImportBatch.objects.exists())
        self.assertFalse(ImportOperation.objects.exists())
        self.assertFalse(AuditEvent.objects.filter(action="dataset_imported").exists())

    def partial_write(self, directory, failure=None):
        """Fail after real bytes reach disk, rather than just failing to open."""
        original_open = Path.open

        class InterruptedWriter:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.stream.close()

            def write(self, content):
                self.stream.write(content[:12])
                self.stream.flush()
                raise failure or OSError("simulated interrupted disk write")

        def opened(path, mode="r", *args, **kwargs):
            stream = original_open(path, mode, *args, **kwargs)
            if mode == "xb" and path.parent == self.storage / directory:
                return InterruptedWriter(stream)
            return stream

        return patch.object(Path, "open", opened)

    def failed_read(self, failure):
        original_open = Path.open

        class UnreadableFile:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self, size):
                raise failure

        def opened(path, mode="r", *args, **kwargs):
            if mode == "rb" and path.parent in (self.storage / "staging", self.storage / "raw"):
                return UnreadableFile()
            return original_open(path, mode, *args, **kwargs)

        return patch.object(Path, "open", opened)

    def test_bad_csv_then_valid_preview_and_commit_can_continue(self):
        response = self.preview(b"Member_number,Date,itemDescription\n1001,01-01-2015,\xff\n")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(BasketItem.objects.exists())
        self.assert_no_import()
        self.assertFalse(list((self.storage / "staging").iterdir()))
        self.assertEqual(self.preview().status_code, 200)
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 1)

    def test_worker_exit_during_preview_and_commit_does_not_stop_the_next_request(self):
        marker = self.storage / "worker-exits.txt"
        stop = partial(stop_test_worker, marker)
        with patch("data_processing.import_worker._clean", stop):
            failed = self.preview()
        self.assertContains(failed, "processing was interrupted", status_code=503)
        self.assertNotIn("pending_import", self.client.session)
        self.assert_no_import()
        self.assertEqual(self.preview().status_code, 200)
        with patch("data_processing.import_worker._clean", stop):
            failed = self.commit()
        self.assertContains(failed, "processing was interrupted", status_code=503)
        self.assert_no_import()
        self.assertFalse(BasketItem.objects.exists())
        self.assertFalse(list((self.storage / "raw").iterdir()))
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(BasketItem.objects.count(), 1)
        params = {"source": "last", "report": self.client.session["last_import"]["report_id"]}
        with patch("data_processing.import_worker._clean", stop):
            failed = self.client.get("/exports/rejected/", params)
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(self.client.get("/exports/rejected/", params).status_code, 200)
        self.assertEqual(marker.read_text(encoding="ascii").splitlines(), ["exit"] * 3)
        self.assertEqual(BasketItem.objects.count(), 1)

    def test_upload_read_oserror_is_reported_and_next_upload_succeeds(self):
        uploaded = SimpleUploadedFile("groceries.csv", self.CSV)
        uploaded.file = Mock(read=Mock(side_effect=OSError("simulated unreadable upload")))
        with patch("backend.views.imports.ImportForm.clean_file", return_value=uploaded):
            response = self.preview()
        self.assertIn(response.status_code, (400, 503))
        self.assertContains(response, "read", status_code=response.status_code)
        self.assert_no_import()
        self.assertFalse(BasketItem.objects.exists())
        self.assertFalse(list((self.storage / "staging").iterdir()))
        self.assertEqual(self.preview().status_code, 200)
        self.assertEqual(self.commit().status_code, 302)

    def test_closed_upload_stream_is_reported_without_server_error(self):
        uploaded = SimpleUploadedFile("groceries.csv", self.CSV)
        uploaded.file = Mock(read=Mock(side_effect=ValueError("read of closed file")))
        with patch("backend.views.imports.ImportForm.clean_file", return_value=uploaded):
            response = self.preview()
        self.assertIn(response.status_code, (400, 503))
        self.assert_no_import()
        self.assertEqual(self.preview().status_code, 200)

    def test_interrupted_staging_write_removes_partial_file_and_can_retry(self):
        with self.partial_write("staging"):
            response = self.preview()
        self.assertIn(response.status_code, (400, 503))
        self.assert_no_import()
        self.assertFalse(list((self.storage / "staging").iterdir()))
        self.assertNotIn("pending_import", self.client.session)
        self.assertEqual(self.preview().status_code, 200)

    def test_worker_type_error_is_unavailable_without_exposing_input(self):
        with patch("data_processing.import_worker.ProcessPoolExecutor") as pool:
            future = pool.return_value.__enter__.return_value.submit.return_value
            future.result.side_effect = TypeError("internal-worker-detail")
            result = self.preview()
        self.assertContains(result, "processing was interrupted", status_code=503)
        self.assertNotIn(b"internal-worker-detail", result.content)
        self.assertNotIn("pending_import", self.client.session)
        self.assert_no_import()

    def test_failed_new_preview_preserves_previous_preview(self):
        self.assertEqual(self.preview().status_code, 200)
        pending = dict(self.client.session["pending_import"])
        with self.partial_write("staging"):
            response = self.preview(self.CSV.replace(b"milk", b"bread"))
        self.assertIn(response.status_code, (400, 503))
        self.assertEqual(self.client.session["pending_import"], pending)
        self.assertEqual(len(list((self.storage / "staging").iterdir())), 1)
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(BasketItem.objects.get().item.name, "milk")

    def test_closed_staging_writer_is_reported_and_partial_file_is_removed(self):
        with self.partial_write("staging", ValueError("write to closed file")):
            response = self.preview()
        self.assertEqual(response.status_code, 503)
        self.assert_no_import()
        self.assertFalse(list((self.storage / "staging").iterdir()))
        self.assertEqual(self.preview().status_code, 200)

    def test_previous_preview_cleanup_failure_does_not_block_new_preview(self):
        self.assertEqual(self.preview().status_code, 200)
        old_token = self.client.session["pending_import"]["token"]
        old_path = self.storage / "staging" / f"{old_token}.csv"
        original_unlink = Path.unlink

        def unlink(path, *args, **kwargs):
            if path == old_path:
                raise OSError("simulated old-file cleanup failure")
            return original_unlink(path, *args, **kwargs)

        with patch.object(Path, "unlink", unlink):
            with self.assertLogs("basket.imports", level="WARNING"):
                response = self.preview(self.CSV.replace(b"milk", b"bread"))
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(self.client.session["pending_import"]["token"], old_token)
        self.assert_no_import()
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(BasketItem.objects.get().item.name, "bread")

    def test_interrupted_archive_write_preserves_dataset_and_confirmation(self):
        original = BasketRepository().add(BasketRecord("old", date(2014, 1, 1), "bread"))
        self.assertEqual(self.preview(mode="replace").status_code, 200)
        pending = dict(self.client.session["pending_import"])
        with self.partial_write("raw"):
            response = self.commit()
        self.assertEqual(response.status_code, 503)
        self.assert_no_import()
        self.assertEqual(self.client.session["pending_import"], pending)
        self.assertEqual(BasketItem.objects.get().pk, original.record_id)
        self.assertFalse(list((self.storage / "raw").iterdir()))
        self.assertEqual(self.commit().status_code, 302)
        self.assertEqual(BasketItem.objects.get().item.name, "milk")

    def test_commit_read_failure_preserves_preview_for_retry(self):
        self.assertEqual(self.preview().status_code, 200)
        with self.failed_read(ValueError("read of closed file")):
            response = self.commit()
        self.assertIn(response.status_code, (400, 503))
        self.assert_no_import()
        self.assertFalse(BasketItem.objects.exists())
        self.assertFalse(list((self.storage / "raw").iterdir()))
        self.assertEqual(self.commit().status_code, 302)

    def test_rejected_report_read_failure_is_recoverable(self):
        content = self.CSV + b"1002,invalid-date,eggs\n"
        self.assertEqual(self.preview(content).status_code, 200)
        params = {"report": self.client.session["pending_import"]["report_id"]}
        with self.failed_read(ValueError("read of closed file")):
            response = self.client.get("/exports/rejected/", params)
        self.assertIn(response.status_code, (400, 503))
        self.assert_no_import()
        self.assertEqual(self.client.get("/exports/rejected/", params).status_code, 200)

    def test_rejected_report_directory_failure_is_recoverable(self):
        self.assertEqual(self.preview().status_code, 200)
        original_mkdir = Path.mkdir

        def mkdir(path, *args, **kwargs):
            if path == self.storage / "staging":
                raise OSError("simulated directory unavailable")
            return original_mkdir(path, *args, **kwargs)

        params = {"report": self.client.session["pending_import"]["report_id"]}
        with patch.object(Path, "mkdir", mkdir):
            response = self.client.get("/exports/rejected/", params)
        self.assertIn(response.status_code, (400, 503))
        self.assert_no_import()
        self.assertEqual(self.client.get("/exports/rejected/", params).status_code, 200)

    def test_corrupt_session_details_are_rejected_and_new_preview_recovers(self):
        self.assertEqual(self.preview().status_code, 200)
        valid = dict(self.client.session["pending_import"])
        corrupt_values = [
            "broken", {"user_id": self.actor.pk},
            {**valid, "created_at": "yesterday"}, {**valid, "token": 42},
            {**valid, "date_format": []}, {**valid, "duplicate_policy": {}},
            {**valid, "created_at": 10 ** 400}, {**valid, "created_at": float("nan")},
            {**valid, "created_at": float("inf")}, {**valid, "created_at": True},
        ]
        for corrupt in corrupt_values:
            with self.subTest(metadata=corrupt):
                cache.clear()
                session = self.client.session
                session["pending_import"] = corrupt
                session.save()
                response = self.client.post("/imports/", {"action": "commit", "token": valid["token"]})
                self.assertEqual(response.status_code, 400)
                report = self.client.get("/exports/rejected/", {"report": valid["report_id"]})
                self.assertEqual(report.status_code, 400)
                self.assert_no_import()
        self.assertEqual(self.preview().status_code, 200)
        self.assertEqual(self.commit().status_code, 302)

    def test_database_failure_rolls_back_replacement_and_removes_archive(self):
        old = BasketRepository().add(BasketRecord("old", date(2014, 1, 1), "bread"))
        self.assertEqual(self.preview(mode="replace").status_code, 200)
        with patch("backend.services.import_service.record_activity", side_effect=DatabaseError("audit unavailable")):
            response = self.commit()
        self.assertEqual(response.status_code, 503)
        self.assert_no_import()
        self.assertEqual(BasketItem.objects.get().pk, old.record_id)
        self.assertFalse(list((self.storage / "raw").iterdir()))
        self.assertEqual(self.commit().status_code, 302)

    def test_programming_error_propagates_but_rolls_back_and_cleans_archive(self):
        self.assertEqual(self.preview().status_code, 200)
        with patch("backend.services.import_service.record_activity", side_effect=RuntimeError("programming bug")):
            with self.assertRaisesRegex(RuntimeError, "programming bug"):
                self.commit()
        self.assert_no_import()
        self.assertFalse(BasketItem.objects.exists())
        self.assertFalse(list((self.storage / "raw").iterdir()))
        self.assertEqual(self.commit().status_code, 302)
