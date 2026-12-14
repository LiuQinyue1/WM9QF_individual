"""Exercise first-run decisions without modifying user data or the trust store."""

import os
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings

import local_setup
from backend.traffic import PRODUCTION_LIMITS, local_limits
from database.models import BasketItem, ImportBatch


class LocalOptionsTests(SimpleTestCase):
    def test_defaults_and_mode_conflicts(self):
        opts = local_setup.arguments(["setup"])
        self.assertEqual(opts.date_format, "iso")
        self.assertIsNone(opts.csv)
        self.assertFalse(opts.empty)
        for args in (
            ["demo", "--csv", "file.csv"],
            ["setup", "--empty", "--csv", "file.csv"],
            ["setup", "--date-format", "dmy"],
            ["setup", "--transfer"],
            ["setup", "--transfer", "--empty"],
            ["setup", "--transfer", "--csv", "README.md", "--date-format", "dmy"],
            ["setup", "--csv", "missing-csv-22da9e30.csv"],
        ):
            with self.subTest(args=args), redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                local_setup.arguments(args)

    def test_launchers_refuse_production_before_loading_django(self):
        with patch.dict(os.environ, {"BASKET_ENV": "production"}):
            for path in (None, Path("test-demo")):
                with self.subTest(path=path), self.assertRaisesRegex(RuntimeError, "production"):
                    local_setup.initialise(path)

    def test_persistent_setup_refuses_other_storage_and_encrypted_sites(self):
        with patch.dict(os.environ, {"BASKET_ENV": "development", "BASKET_STORAGE_DIR": "other"}):
            with self.assertRaisesRegex(RuntimeError, "custom storage"):
                local_setup.initialise()
            os.environ["BASKET_STORAGE_DIR"] = str(local_setup.ROOT / "storage")
            os.environ["BASKET_SECURE_LOCAL"] = "1"
            with self.assertRaisesRegex(RuntimeError, "encrypted site"):
                local_setup.initialise()

    def test_local_rates_keep_all_site_ceilings_and_default_login(self):
        configured = local_limits({"dynamic": 300, "analysis": 90, "chart": 240})
        self.assertEqual(configured["chart"], (240, 360))
        self.assertEqual(configured["login"], (10, 60))
        self.assertEqual(local_limits({}), PRODUCTION_LIMITS)
        self.assertEqual(PRODUCTION_LIMITS["chart"], (120, 360))
        for name, (_, ceiling) in PRODUCTION_LIMITS.items():
            self.assertEqual(ceiling, configured[name][1])

    def test_invalid_rate_fails_before_use(self):
        for value in (0, -1, True, 12.5, "240", 361):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "rate_limits.chart"):
                local_limits({"chart": value})

    def test_demo_notice_is_specific_to_demo(self):
        url = "/accounts/login/"
        self.assertNotContains(self.client.get(url), "Temporary demo")
        with override_settings(BASKET_DEMO=True):
            self.assertContains(self.client.get(url), "Temporary demo")


class FirstImportTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        storage = Path(folder.name) / "storage"
        (storage / "database").mkdir(parents=True)
        configured = override_settings(STORAGE_DIR=storage)
        configured.enable()
        self.addCleanup(configured.disable)
        self.csv = Path(folder.name) / "export (copy).csv"
        self.csv.write_text(
            "Member_number,Date,itemDescription\n"
            "001,2015-02-01,whole milk\n001,2015-02-01,whole milk\n", encoding="utf-8"
        )

    def test_transfer_preserves_repetitions_and_refuses_to_mix_files(self):
        with redirect_stdout(StringIO()):
            local_setup.load_once(self.csv, "iso", explicit=True)
            local_setup.load_once(self.csv, "iso")
        self.assertEqual(BasketItem.objects.count(), 2)
        self.assertEqual(ImportBatch.objects.count(), 1)
        self.assertEqual(BasketItem.objects.first().transaction.member_id, "001")
        with self.assertRaisesRegex(RuntimeError, "Existing records"):
            local_setup.load_once(self.csv, "iso", explicit=True)
        self.assertEqual(BasketItem.objects.count(), 2)

    def test_transfer_reaches_the_local_command_only_for_an_explicit_file(self):
        opts = local_setup.arguments([
            "setup", "--transfer", "--csv", str(self.csv), "--prepare-only",
        ])
        with (
            patch("local_setup.initialise"),
            patch("local_setup.prepare_schema"),
            patch("django.core.management.call_command") as command,
            redirect_stdout(StringIO()),
        ):
            local_setup.persistent(opts)
        self.assertEqual(len(command.call_args_list), 2)
        call = command.call_args_list[0]
        self.assertEqual(call.args, ("load_dataset", str(self.csv)))
        self.assertEqual(call.kwargs, {
            "transfer": True, "date_format": "iso", "duplicate_policy": "preserve",
        })

    def test_empty_preparation_survives_a_later_default_setup(self):
        with (
            patch("local_setup.initialise"),
            patch("local_setup.prepare_schema"),
            patch("django.core.management.call_command"),
            patch("local_setup.load_once") as load,
            redirect_stdout(StringIO()) as output,
        ):
            local_setup.persistent(local_setup.arguments(["setup", "--empty", "--prepare-only"]))
            self.assertIn("Setup_BasketLab.cmd --empty", output.getvalue())
            local_setup.persistent(local_setup.arguments(["setup", "--prepare-only"]))
            load.assert_not_called()
            local_setup.persistent(local_setup.arguments([
                "setup", "--csv", str(self.csv), "--prepare-only",
            ]))
            load.assert_called_once_with(self.csv, "iso", explicit=True, transfer=False)

    def test_existing_user_keeps_intentionally_empty_database(self):
        get_user_model().objects.create_user("site-owner")
        with patch("django.core.management.call_command") as command, redirect_stdout(StringIO()):
            local_setup.load_once(local_setup.EXAMPLE, "iso")
        command.assert_not_called()
        self.assertFalse(BasketItem.objects.exists())

    def test_prepare_only_never_creates_an_account_or_starts_a_server(self):
        opts = local_setup.arguments(["setup", "--empty", "--prepare-only"])
        with (
            patch("local_setup.initialise"),
            patch("local_setup.prepare_schema"),
            patch("django.core.management.call_command") as command,
            redirect_stdout(StringIO()),
        ):
            local_setup.persistent(opts)
        command.assert_called_once_with("runhttps", prepare_only=True)
        self.assertFalse(get_user_model().objects.exists())
