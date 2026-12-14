"""In-process traffic budget tests. Each test uses an independent temporary ledger."""

import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from backend import traffic


class TrafficTests(SimpleTestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="basket-traffic-")
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        settings = override_settings(STORAGE_DIR=self.directory)
        settings.enable()
        self.addCleanup(settings.disable)
        self.requests = RequestFactory()
        self.downstream = Mock(side_effect=lambda request: HttpResponse("OK"))
        self.guard = traffic.TrafficGuard(self.downstream)
        self.clock = Mock(return_value=601)
        mock_time = patch.object(traffic, "time", time=self.clock, monotonic=self.clock)
        mock_time.start()
        self.addCleanup(mock_time.stop)

    def test_shared_budget_rejects_before_parsing_and_resets_next_minute(self):
        second_worker = traffic.TrafficGuard(self.downstream)
        with patch.dict(traffic.LIMITS, {"login": (1, 4)}):
            first = self.requests.post("/accounts/login/", HTTP_X_FORWARDED_FOR="192.0.2.1")
            second = self.requests.post("/accounts/login/", HTTP_X_FORWARDED_FOR="192.0.2.2")
            self.assertEqual(self.guard(first).status_code, 200)
            response = second_worker(second)
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response["Retry-After"], "59")
            self.assertEqual(response["Cache-Control"], "no-store")
            self.assertFalse(second._read_started)
            self.downstream.assert_called_once()
            self.assertEqual(second_worker(self.requests.get("/accounts/session/")).status_code, 200)
            self.clock.return_value = 660
            self.assertEqual(second_worker(second).status_code, 200)
        with closing(traffic._ledger()) as db:
            rows = db.execute("SELECT minute, length(address) FROM counts").fetchall()
            self.assertEqual(set(rows), {(11, 0), (11, 32)})

    def test_global_cap_spans_addresses_and_paths(self):
        with patch.dict(traffic.LIMITS, {"dynamic": (1, 2)}):
            for i in (1, 2):
                request = self.requests.get("/queries/", REMOTE_ADDR=f"192.0.2.{i}")
                self.assertEqual(self.guard(request).status_code, 200)
            denied = self.requests.get("/records/", REMOTE_ADDR="192.0.2.3")
            self.assertEqual(self.guard(denied).status_code, 429)

    def test_heavy_and_auth_routes_have_separate_admission_limits(self):
        routes = {
            "heartbeat": "/accounts/session/", "login": "/accounts/login/", "export": "/exports/records/", "report": "/queries/",
            "analysis": "/analytics/", "chart": "/charts/items.svg", "import": "/imports/",
        }
        for category, path in routes.items():
            method = self.requests.post if category in ("import", "login") else self.requests.get
            with self.subTest(category=category), patch.dict(traffic.LIMITS, {category: (1, 2)}):
                self.assertEqual(self.guard(method(path)).status_code, 200)
                self.assertEqual(self.guard(method(path)).status_code, 429)

    def test_private_ledger_is_optional_only_for_lightweight_reads(self):
        with patch.object(traffic, "_ledger", side_effect=sqlite3.OperationalError("busy")):
            for path in ("/static/js/app.js", "/health/"):
                self.assertEqual(self.guard(self.requests.get(path)).status_code, 200)
            for request in (self.requests.get("/accounts/session/"), self.requests.post("/accounts/session/"), self.requests.get("/queries/")):
                response = self.guard(request)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response["Retry-After"], "2")
            self.assertEqual(self.downstream.call_count, 2)
        self.assertFalse((self.directory / "traffic").exists())

    def test_import_and_total_concurrency_and_recovery_after_worker_exit(self):
        with patch.object(traffic, "MAX_IMPORTS", 1), patch.object(traffic, "MAX_HEAVY", 2):
            self.assertIsNone(traffic._admit("import", b"worker-a", "first"))
            self.assertEqual(self.guard(self.requests.post("/imports/")).status_code, 503)
            self.assertIsNone(traffic._admit("analysis", b"worker-b", "second"))
            self.assertEqual(self.guard(self.requests.get("/queries/")).status_code, 503)
            self.assertEqual(self.guard(self.requests.get("/records/")).status_code, 200)
            self.clock.return_value += traffic.LEASE_SECONDS
            self.assertEqual(self.guard(self.requests.post("/imports/")).status_code, 200)

    def test_exception_does_not_leak_a_lease(self):
        with patch.object(traffic, "MAX_HEAVY", 1):
            broken = traffic.TrafficGuard(Mock(side_effect=RuntimeError("simulated")))
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                broken(self.requests.get("/analytics/"))
            self.assertEqual(self.guard(self.requests.get("/analytics/")).status_code, 200)

    def test_failed_release_does_not_replace_a_completed_response(self):
        db = traffic._ledger()
        with patch.object(traffic, "_ledger", side_effect=[db, OSError("storage unavailable")]):
            self.assertEqual(self.guard(self.requests.post("/imports/")).status_code, 200)
