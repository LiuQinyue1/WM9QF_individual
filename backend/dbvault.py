"""Offline, verified SQLCipher conversion. Run as python -m backend.dbvault."""

import argparse
import hashlib
import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

HEADER = b"SQLite format 3\x00"
# Schema objects, row counts per table, and the two SQLite version fields.
Inventory = tuple[list, dict[str, int], dict[str, int]]


class VaultError(Exception):
    """Safe operator-facing diagnostic, never a SQL statement or key."""


def _driver() -> Any:
    """Import the SQLCipher DB-API module or explain how to install it."""
    try:
        from sqlcipher3 import dbapi2
    except ImportError:
        raise VaultError("Install the sqlcipher3 wheel for this Python version first.") from None
    return dbapi2


def _key_spec(key: bytes) -> str:
    """Return the raw-key literal for a validated 32-byte key."""
    if not isinstance(key, bytes) or len(key) != 32:
        raise VaultError("The database key must be exactly 32 bytes.")
    # SQLCipher's raw-key syntax takes precisely 64 hex digits.
    return "x'" + key.hex() + "'"


def _require_cipher(connection: Any) -> None:
    """Confirm that the driver provides SQLCipher."""
    version = connection.execute("PRAGMA cipher_version").fetchone()
    if not version or not version[0]:
        raise VaultError("The database driver has no SQLCipher support.")
    connection.execute("PRAGMA temp_store = MEMORY")


def unlock(connection: Any, key: bytes) -> None:
    """Fail immediately on a missing cipher or an incorrect key."""
    # SQLite PRAGMA assignments have no bind parameters. Only the validated,
    # fixed-length hex encoding above can reach this raw, unlogged statement.
    connection.execute(f'''PRAGMA key = "{_key_spec(key)}"''')
    _require_cipher(connection)
    connection.execute("SELECT count(*) FROM sqlite_master").fetchone()


def _check_path(path: Path, *, new: bool = False, encrypted: bool = False) -> None:
    """Check that a database path is safe to read or to create."""
    if path.is_symlink() or not path.parent.is_dir():
        raise VaultError("Select a regular file in an existing private directory.")
    if any(os.path.lexists(str(path) + ext) for ext in ("-journal", "-shm", "-wal")):
        raise VaultError("Database sidecar found. Stop all writers and close the database cleanly.")
    if new:
        if os.path.lexists(path):
            raise VaultError("The destination already exists. Choose a new file.")
        return
    if not path.is_file() or path.stat().st_nlink != 1:
        raise VaultError("A single regular source database file is required.")
    with path.open("rb") as stream:
        header = stream.read(len(HEADER))
    is_plaintext = header == HEADER
    if len(header) != len(HEADER) or is_plaintext != (not encrypted):
        raise VaultError("Unexpected file format. Check whether conversion already ran.")


def _digest(path: Path) -> bytes:
    """Return the SHA-256 digest of a file."""
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def _inventory(connection: Any) -> Inventory:
    """Check integrity and list objects, row counts and versions."""
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise VaultError("Database integrity check failed.")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise VaultError("Database foreign key check failed.")
    objects = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_master "
        "WHERE substr(name, 1, 7) != 'sqlite_' ORDER BY type, name"
    ).fetchall()
    counts = {}
    for kind, name, _, _ in objects:
        if kind == "table":
            quoted = '"' + name.replace('"', '""') + '"'
            counts[name] = connection.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
    if not counts:
        raise VaultError("No application tables found. Refusing to replace the source.")
    versions = {
        field: connection.execute(f"PRAGMA {field}").fetchone()[0]
        for field in ("application_id", "user_version")
    }
    return objects, counts, versions


@contextmanager
def _staging(parent: Path) -> Iterator[Path]:
    """Yield a temporary database path and remove it afterwards."""
    fd, name = tempfile.mkstemp(dir=parent, prefix=".basket-convert-", suffix=".tmp")
    os.close(fd)
    path = Path(name)
    try:
        yield path
    finally:
        for ext in ("-journal", "-shm", "-wal", ""):
            Path(name + ext).unlink(missing_ok=True)


def _convert(source: Path, staging: Path, key: bytes, *, decrypt: bool) -> Inventory:
    """Copy all objects under a lock. Reopen the result independently afterwards."""
    with closing(_driver().connect(str(source), isolation_level=None, timeout=1)) as db:
        if decrypt:
            unlock(db, key)
        else:
            _require_cipher(db)
        if db.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal":
            raise VaultError("Offline conversion requires a clean DELETE-mode journal.")
        # Bind the path as data. The destination is empty and the key is never logged.
        db.execute(
            "ATTACH DATABASE ? AS converted KEY ?",
            (str(staging), "" if decrypt else _key_spec(key)),
        )
        db.execute("BEGIN EXCLUSIVE")
        try:
            before = _inventory(db)
            db.execute("SELECT sqlcipher_export('converted')").fetchone()
            for field, value in before[2].items():
                db.execute(f"PRAGMA converted.{field} = {int(value)}")
            db.execute("COMMIT")
        except BaseException:
            db.rollback()
            raise
        db.execute("DETACH DATABASE converted")
    if verify(staging, None if decrypt else key) != before:
        raise VaultError("The exported schema or row counts differ from the original.")
    return before


def verify(path: Path, key: bytes | None) -> Inventory:
    """Check format, encryption, SQLite integrity, foreign keys and object inventory."""
    _check_path(path, encrypted=key is not None)
    with closing(_driver().connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if key is not None:
            unlock(db, key)
            if db.execute("PRAGMA cipher_integrity_check").fetchall() not in ([], [("ok",)]):
                raise VaultError("Encrypted page integrity check failed.")
        else:
            _require_cipher(db)
        return _inventory(db)


def encrypt(
    database: Path, backup: Path, key: bytes, *, migrate: Callable[[Path], None] | None = None
) -> Inventory:
    """Replace the closed plaintext database only after checking both encrypted copies."""
    _key_spec(key)
    _check_path(database)
    _check_path(backup, new=True)
    original = _digest(database)
    with _staging(database.parent) as staged:
        inventory = _convert(database, staged, key, decrypt=False)
        fd = os.open(
            backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
        )
        with os.fdopen(fd, "wb") as out:
            with staged.open("rb") as stream:
                shutil.copyfileobj(stream, out)
            out.flush()
            os.fsync(out.fileno())
        if verify(backup, key) != inventory or _digest(staged) != _digest(backup):
            raise VaultError("Encrypted backup verification failed. Source was not replaced.")
        if migrate is not None:
            migrate(staged)
            after = verify(staged, key)
            for table in ("members", "items", "transactions", "basket_items", "auth_user",
                          "audit_events", "import_batches", "import_operations"):
                if table in inventory[1] and after[1].get(table) != inventory[1][table]:
                    raise VaultError("Migration changed the number of stored records.")
        _check_path(database)
        if original != _digest(database):
            raise VaultError("Source changed. Stop the application before converting.")
        os.replace(staged, database)
    return inventory


def restore(database: Path, backup: Path, key: bytes) -> Inventory:
    """Write an explicitly requested plaintext recovery copy without overwriting any file."""
    _key_spec(key)
    _check_path(backup, encrypted=True)
    _check_path(database, new=True)
    with _staging(database.parent) as staged:
        inventory = _convert(backup, staged, key, decrypt=True)
        # Exclusive publish on a local filesystem. Refuse if a file appeared mid-copy.
        if os.name == "nt":
            # Same directory, atomic, and Windows refuses an existing destination.
            # This also works in private folders without hard-link privileges.
            os.rename(staged, database)
        else:
            os.link(staged, database)
    return inventory


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested vault action and return a process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("encrypt", "restore", "verify"))
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--backup", type=Path)
    args = parser.parse_args(argv)
    if (args.action == "verify") != (args.backup is None):
        parser.error("--backup is required for encrypt/restore and cannot be used with verify.")
    try:
        from backend.keyring_local import database_key

        key = database_key()
        _key_spec(key)
        if args.action == "verify":
            inventory = verify(args.database, key)
        elif args.action == "encrypt":
            inventory = encrypt(args.database, args.backup, key)
        else:
            inventory = restore(args.database, args.backup, key)
    except VaultError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        # DB-API and filesystem exceptions can contain sensitive SQL and paths.
        print(
            "Database operation failed. Check key, driver, free space, and offline status.",
            file=sys.stderr,
        )
        return 1
    label = "Plaintext recovery copy" if args.action == "restore" else "Encrypted database"
    print(f"{label} verified. Tables: {len(inventory[1])}. Rows: {sum(inventory[1].values())}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
