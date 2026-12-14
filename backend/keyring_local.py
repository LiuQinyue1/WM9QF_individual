"""Private Windows master key plus an independent, password-wrapped recovery copy."""

import argparse
import ctypes
import hashlib
import hmac
import os
import secrets
import sys
from ctypes import wintypes
from functools import lru_cache
from getpass import getpass
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

TAG = b"BasketLab/key-recovery/v1"
BASE = Path(__file__).resolve().parents[1]


def locations() -> tuple[Path, Path]:
    """Return the protected key path and the recovery file path."""
    storage = Path(os.getenv("BASKET_STORAGE_DIR", BASE / "storage")).resolve()
    name = hashlib.sha256(os.path.normcase(str(storage)).encode()).hexdigest()[:24]
    return (Path(os.environ["LOCALAPPDATA"]) / "BasketLab" / "keys" / (name + ".dpapi"),
            storage / "recovery" / "database-key.blk")


class _Blob(ctypes.Structure):
    """Mirror the Windows DATA_BLOB structure."""

    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _dpapi(data: bytes, *, decrypt: bool = False) -> bytes:
    """Protect or unprotect bytes for the current Windows user."""
    if os.name != "nt":
        raise RuntimeError(
            "Windows user key unavailable. Supply the database key via a secret manager."
        )
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    action = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    action.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    action.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    result = _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN. Do not request machine scope.
    if not action(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise RuntimeError(
            "Windows could not unlock this key. Use the original account or recover it."
        )
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(result.data, 0, result.size)
        kernel.LocalFree(result.data)


def _wrap_key(passphrase: str, salt: bytes) -> bytes:
    """Derive the wrapping key from the recovery passphrase."""
    return Scrypt(salt=salt, length=32, n=2**16, r=8, p=1).derive(passphrase.encode())


def _pack(key: bytes, password: str) -> bytes:
    """Encrypt the database key under the recovery passphrase."""
    if len(key) != 32 or len(password) < 14:
        raise ValueError("Choose a separate recovery passphrase of at least 14 characters.")
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    return TAG + salt + nonce + AESGCM(_wrap_key(password, salt)).encrypt(nonce, key, TAG)


def _unpack(payload: bytes, password: str) -> bytes:
    """Decrypt the database key from a recovery file."""
    if not payload.startswith(TAG) or len(payload) != len(TAG) + 76:
        raise ValueError("Invalid recovery file.")
    body = payload[len(TAG):]
    return AESGCM(_wrap_key(password, body[:16])).decrypt(body[16:28], body[28:], TAG)


def _save_new(path: Path, blob: bytes) -> None:
    """Write a new key file, refusing links and existing files."""
    path.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Linked key paths are not allowed.")
    with path.open("xb") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())


@lru_cache(maxsize=1)
def database_key() -> bytes:
    """Return the 32-byte database key from the environment or the local store."""
    raw = os.environ.get("BASKET_DB_KEY_HEX")
    if raw is not None:
        try:
            key = bytes.fromhex(raw)
        except ValueError:
            raise ValueError("Database key must contain exactly 64 hex digits.") from None
    else:
        if os.environ.get("BASKET_ENV") == "production":
            raise ValueError("Production requires BASKET_DB_KEY_HEX from your secret manager.")
        path, _ = locations()
        if not path.is_file() or path.is_symlink():
            raise ValueError(
                "Local key missing. Run the secure launcher or restore your recovery file."
            )
        key = _dpapi(path.read_bytes(), decrypt=True)
    if len(key) != 32:
        raise ValueError("Database key must be exactly 32 bytes.")
    return key


def signing_key() -> str:
    """Derive Django's signing secret from the database key."""
    return hmac.digest(database_key(), b"BasketLab/local-django-secret/v1", "sha512").hex()


def prepare() -> None:
    """Verify the existing key, or create one with a recovery copy."""
    if "BASKET_DB_KEY_HEX" in os.environ:
        database_key()
        return
    protected, recovery = locations()
    if protected.exists():
        database_key()
        if not recovery.exists():
            raise ValueError("Restore storage/recovery/database-key.blk before starting.")
        return
    db = recovery.parent.parent / "database" / "baskets.sqlite3"
    if recovery.exists():
        raise ValueError("This database already has recovery material. Use the recover command.")
    if db.exists():
        with db.open("rb") as f:
            if f.read(16) != b"SQLite format 3\x00":
                raise ValueError("Cannot create another key for an existing encrypted database.")
    if not sys.stdin.isatty():
        raise ValueError("Run initial key setup in a private interactive terminal.")
    print("Keep this new passphrase and a separate copy of storage/recovery/database-key.blk.")
    pw = getpass("Create a database recovery passphrase (14+ characters, hidden): ")
    if pw != getpass("Repeat the recovery passphrase: "):
        raise ValueError("Recovery passphrases did not match. No database changes made.")
    key = secrets.token_bytes(32)
    blob = _dpapi(key)
    backup = _pack(key, pw)
    if _dpapi(blob, decrypt=True) != key or _unpack(backup, pw) != key:
        raise RuntimeError("Could not verify both forms of the database key.")
    _save_new(recovery, backup)
    _save_new(protected, blob)
    database_key.cache_clear()
    if not hmac.compare_digest(database_key(), key):
        raise RuntimeError("Could not reopen the protected local key.")


def recover(path: Path | None) -> None:
    """Restore the local key from a recovery file and its passphrase."""
    if not sys.stdin.isatty() or "BASKET_DB_KEY_HEX" in os.environ:
        raise ValueError("Run recovery in a private Windows terminal without a key override.")
    protected, recovery = locations()
    if protected.exists():
        raise ValueError("The local key exists. No key will be overwritten.")
    data = (path or recovery).read_bytes()
    key = _unpack(data, getpass("Recovery passphrase: "))
    db = recovery.parent.parent / "database" / "baskets.sqlite3"
    if db.exists():
        with db.open("rb") as f:
            encrypted = f.read(16) != b"SQLite format 3\x00"
        if encrypted:
            from backend.dbvault import verify
            verify(db, key)
    if not recovery.exists():
        _save_new(recovery, data)
    elif not hmac.compare_digest(recovery.read_bytes(), data):
        raise ValueError("Conflicting recovery file. Refusing to overwrite it.")
    _save_new(protected, _dpapi(key))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "recover"])
    parser.add_argument("--file", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "init":
            prepare()
        else:
            recover(args.file)
        print("Database key ready. No plaintext key was printed.")
    except (ValueError, RuntimeError) as exc:
        sys.exit(str(exc))
    except Exception:
        sys.exit("Key setup failed. Check file permissions, recovery file and passphrase.")
