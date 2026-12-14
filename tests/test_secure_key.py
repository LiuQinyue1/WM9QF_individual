"""Local key storage and database key handling tests."""

import os
import secrets
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipUnless

from cryptography.exceptions import InvalidTag

from backend import keyring_local as k


class ProtectedKeyTests(TestCase):
    def test_password_recovery_and_authentication(self):
        key, pw = secrets.token_bytes(32), secrets.token_urlsafe(20)
        packed = k._pack(key, pw)
        self.assertNotIn(key, packed)
        self.assertEqual(key, k._unpack(packed, pw))
        with self.assertRaises(InvalidTag):
            k._unpack(packed, pw + "x")
        with self.assertRaises(InvalidTag):
            k._unpack(packed[:-1] + bytes([packed[-1] ^ 1]), pw)
        with self.assertRaises(ValueError):
            k._pack(key, "too-short")

    def test_database_key_and_local_signing_secret_are_distinct(self):
        secret = secrets.token_bytes(32)
        with mock.patch.dict(os.environ, BASKET_DB_KEY_HEX=secret.hex()):
            k.database_key.cache_clear()
            self.addCleanup(k.database_key.cache_clear)
            self.assertEqual(k.database_key(), secret)
            self.assertNotIn(secret.hex(), k.signing_key())

    @skipUnless(os.name == "nt", "Windows DPAPI")
    def test_windows_profile_key_and_recovery(self):
        with TemporaryDirectory() as td, mock.patch.dict(os.environ, {
            "BASKET_STORAGE_DIR": td, "LOCALAPPDATA": td, "BASKET_ENV": "development"
        }), mock.patch("sys.stdin.isatty", return_value=True), mock.patch.object(
            k, "getpass", return_value=secrets.token_urlsafe(24)
        ):
            os.environ.pop("BASKET_DB_KEY_HEX", None)
            k.database_key.cache_clear()
            self.addCleanup(k.database_key.cache_clear)
            k.prepare()
            path, backup = k.locations()
            key = k.database_key()
            self.assertNotIn(key, path.read_bytes())
            self.assertNotIn(key, backup.read_bytes())
            with self.assertRaises(ValueError):
                k.recover(None)
            path.unlink()
            k.database_key.cache_clear()
            k.recover(backup)
            self.assertEqual(k.database_key(), key)
