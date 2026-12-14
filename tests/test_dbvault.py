"""Offline safety checks plus native SQLCipher preflight without touching the live project."""

import datetime
import io
import secrets
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend import dbvault


class VaultSafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="basket-vault-")
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.database = self.directory / "baskets.sqlite3"
        self.backup = self.directory / "recovery copy.sqlite3"
        self.key = secrets.token_bytes(32)
        with closing(sqlite3.connect(self.database)) as conn:
            conn.executescript("""
                PRAGMA user_version = 17;
                PRAGMA application_id = 77;
                CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE);
                CREATE TABLE details (id INTEGER PRIMARY KEY, item_id INTEGER REFERENCES items(id));
                CREATE INDEX by_item ON details(item_id);
                CREATE VIEW items_view AS SELECT name FROM items;
                INSERT INTO items (name) VALUES ('whole milk'), ('fruit');
                INSERT INTO details VALUES (1, 2), (2, 1), (3, 2);
            """)
            self.before = dbvault._inventory(conn)
        self.original_bytes = self.database.read_bytes()

    def test_stdlib_sqlite_is_never_accepted_as_encryption(self):
        with patch.object(dbvault, "_driver", return_value=sqlite3):
            with self.assertRaisesRegex(dbvault.VaultError, "no SQLCipher"):
                dbvault.encrypt(self.database, self.backup, self.key)
        self.assertEqual(self.database.read_bytes(), self.original_bytes)
        self.assertEqual(list(self.directory.iterdir()), [self.database])

    def test_invalid_keys_do_not_reach_driver(self):
        for key in (None, 1, "0" * 32, b"", b"x" * 31, b"x" * 33):
            with self.assertRaises(dbvault.VaultError):
                dbvault.encrypt(self.database, self.backup, key)
        self.assertEqual(self.database.read_bytes(), self.original_bytes)
        self.assertFalse(self.backup.exists())

    def test_rejects_existing_backup_and_plaintext_as_encrypted(self):
        self.backup.write_bytes(b"do not overwrite")
        with self.assertRaises(dbvault.VaultError):
            dbvault.encrypt(self.database, self.backup, self.key)
        with self.assertRaises(dbvault.VaultError):
            dbvault.verify(self.database, self.key)
        self.assertEqual(self.backup.read_bytes(), b"do not overwrite")
        self.assertEqual(self.database.read_bytes(), self.original_bytes)

    def test_sidecar_or_failed_export_prevents_replacement(self):
        sidecar = self.directory / "baskets.sqlite3-wal"
        sidecar.write_bytes(b"active")
        with self.assertRaisesRegex(dbvault.VaultError, "sidecar"):
            dbvault.encrypt(self.database, self.backup, self.key)
        sidecar.unlink()
        with patch.object(dbvault, "_convert", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                dbvault.encrypt(self.database, self.backup, self.key)
        self.assertEqual(self.database.read_bytes(), self.original_bytes)
        self.assertEqual(list(self.directory.iterdir()), [self.database])

    def test_cli_never_prints_driver_error_or_secret(self):
        output = io.StringIO()
        keyring = SimpleNamespace(database_key=lambda: self.key)
        with (
            patch.dict(sys.modules, {"backend.keyring_local": keyring}),
            patch.object(dbvault, "verify", side_effect=RuntimeError(self.key.hex())),
            redirect_stderr(output),
        ):
            result = dbvault.main(["verify", "--database", str(self.database)])
        self.assertEqual(result, 1)
        self.assertNotIn(self.key.hex(), output.getvalue())

    def test_validation_stops_before_publish_when_backup_differs(self):
        def write_fixture(source, path, key, *, decrypt):
            path.write_bytes(b"simulated staging file")
            return self.before

        with (
            patch.object(dbvault, "_convert", side_effect=write_fixture),
            patch.object(dbvault, "verify", return_value=None),
            self.assertRaisesRegex(dbvault.VaultError, "backup verification"),
        ):
            dbvault.encrypt(self.database, self.backup, self.key)
        self.assertEqual(self.database.read_bytes(), self.original_bytes)
        self.assertFalse(list(self.directory.glob(".basket-convert-*")))


    def test_staging_failure_preserves_original_database_and_backup(self):
        def write_fixture(source, path, key, *, decrypt):
            path.write_bytes(b"simulated encrypted file")
            return self.before

        def fail_migration(stage):
            self.assertNotEqual(self.database, stage)
            stage.write_bytes(b"aborted migration")
            raise ValueError("migration interrupted")

        with (
            patch.object(dbvault, "_convert", side_effect=write_fixture),
            patch.object(dbvault, "verify", return_value=self.before),
            self.assertRaisesRegex(ValueError, "migration interrupted"),
        ):
            dbvault.encrypt(self.database, self.backup, self.key, migrate=fail_migration)
        self.assertEqual(self.database.read_bytes(), self.original_bytes)
        self.assertEqual(self.backup.read_bytes(), b"simulated encrypted file")
        self.assertFalse(list(self.directory.glob(".basket-convert-*")))

    def test_missing_records_after_migration_prevent_publication(self):
        def write_fixture(source, path, key, *, decrypt):
            path.write_bytes(b"simulated encrypted file")
            return self.before

        bad = ([], {"items": 0}, {})
        with (
            patch.object(dbvault, "_convert", side_effect=write_fixture),
            patch.object(dbvault, "verify", side_effect=[self.before, bad]),
            self.assertRaisesRegex(dbvault.VaultError, "number of stored records"),
        ):
            dbvault.encrypt(self.database, self.backup, self.key, migrate=lambda staged: None)
        self.assertEqual(self.database.read_bytes(), self.original_bytes)
        self.assertEqual(self.backup.read_bytes(), b"simulated encrypted file")

    def test_source_concurrent_change_is_preserved(self):
        def write_fixture(source, path, key, *, decrypt):
            path.write_bytes(b"simulated staging file")
            with closing(sqlite3.connect(source)) as writer:
                writer.execute("INSERT INTO items(name) VALUES ('rice')")
                writer.commit()
            return self.before

        with (
            patch.object(dbvault, "_convert", side_effect=write_fixture),
            patch.object(dbvault, "verify", return_value=self.before),
            self.assertRaisesRegex(dbvault.VaultError, "Source changed"),
        ):
            dbvault.encrypt(self.database, self.backup, self.key)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM items").fetchone(), (3,))

    @unittest.skipUnless(find_spec("sqlcipher3"), "Install sqlcipher3 for native conversion checks")
    def test_encrypted_roundtrip_and_django_driver(self):
        from django.db import IntegrityError

        from backend.encrypted_sqlite.base import DatabaseWrapper, driver

        dbvault.encrypt(self.database, self.backup, self.key)
        for path in (self.database, self.backup):
            self.assertEqual(dbvault.verify(path, self.key), self.before)
            self.assertFalse(path.read_bytes().startswith(dbvault.HEADER))
            self.assertNotIn(b"whole milk", path.read_bytes())
            with closing(sqlite3.connect(path)) as plain:
                with self.assertRaises(sqlite3.DatabaseError):
                    plain.execute("SELECT * FROM items").fetchall()
            with self.assertRaises((driver.DatabaseError, dbvault.VaultError)):
                dbvault.verify(path, secrets.token_bytes(32))

        wrapper = DatabaseWrapper(
            {"ENGINE": "backend.encrypted_sqlite", "NAME": self.database, "OPTIONS": {}}
        )
        keyring = SimpleNamespace(database_key=lambda: self.key)
        with patch.dict(sys.modules, {"backend.keyring_local": keyring}):
            wrapper.connection = wrapper.get_new_connection(wrapper.get_connection_params())
        with closing(wrapper.connection), closing(wrapper.create_cursor()) as cursor:
            self.assertEqual(cursor.execute("PRAGMA foreign_keys").fetchone(), (1,))
            self.assertEqual(
                cursor.execute("SELECT name FROM items WHERE id=%s", [1]).fetchone(),
                ("whole milk",),
            )
            cursor.execute("CREATE TABLE test_dates(d DATE, t DATETIME)")
            pair = (datetime.date(2026, 1, 1), datetime.datetime(2026, 1, 2, 3, 4))
            cursor.executemany("INSERT INTO test_dates VALUES (%s,%s)", iter([pair]))
            self.assertEqual(cursor.execute("SELECT d,t FROM test_dates").fetchone(), pair)
            self.assertEqual(
                cursor.execute(
                    "SELECT django_date_extract(%(part)s,d) FROM test_dates", {"part": "year"}
                ).fetchone(),
                (2026,),
            )
            with self.assertRaises(IntegrityError), wrapper.wrap_database_errors:
                cursor.execute("INSERT INTO items(name) VALUES (%s)", ["fruit"])

        restored = self.directory / "restored.sqlite3"
        dbvault.restore(restored, self.backup, self.key)
        with self.assertRaises(dbvault.VaultError):
            dbvault.restore(restored, self.backup, self.key)
        with closing(sqlite3.connect(restored)) as plain:
            self.assertEqual(dbvault._inventory(plain), self.before)
            self.assertEqual(plain.execute("SELECT name FROM items WHERE id=2").fetchone(), ("fruit",))
        self.assertEqual(dbvault.verify(self.backup, self.key), self.before)
