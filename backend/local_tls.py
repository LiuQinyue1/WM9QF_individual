"""Generate and reuse an isolated localhost identity without modifying OS trust."""

import hmac
import ipaddress
import os
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.conf import settings
from django.core.management.base import CommandError

LOOPBACK = "127.0.0.1"
CA_NAME = "BasketLab_Local_CA.crt"
_PEM = serialization.Encoding.PEM
_HOSTS = (x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address(LOOPBACK)))
_PERMITTED = (x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_network(LOOPBACK + "/32")))


def cert_directory() -> Path:
    """Directory for locally generated files only. External certs have separate paths."""
    custom = os.environ.get("BASKET_TLS_DIR")
    return Path(custom).expanduser().absolute() if custom else Path(settings.STORAGE_DIR) / "https"


def _write_new(path: Path, data: bytes) -> None:
    """Create a private file and flush it to disk."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags, 0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _builder(
    subject: x509.Name,
    issuer: x509.Name,
    public: ec.EllipticCurvePublicKey,
    signer: ec.EllipticCurvePublicKey,
    now: datetime,
    *,
    ca: bool,
) -> x509.CertificateBuilder:
    """Start a one-year certificate with the shared constraints."""
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .serial_number(x509.random_serial_number())
        .public_key(public)
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=0 if ca else None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=not ca, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=ca, crl_sign=ca,
            encipher_only=False, decipher_only=False,
        ), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer), critical=False)
    )


def _issue(ca_path: Path, cert_path: Path, key_path: Path, password: bytes) -> None:
    """Issue a root and one leaf, keeping the root key only inside this function."""
    signing = ec.generate_private_key(ec.SECP256R1())
    server = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "BasketLab Local CA")])
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    ca = (
        _builder(name, name, signing.public_key(), signing.public_key(), now, ca=True)
        .add_extension(x509.NameConstraints(list(_PERMITTED), None), critical=True)
        .sign(signing, hashes.SHA256())
    )
    leaf = (
        _builder(subject, name, server.public_key(), signing.public_key(), now, ca=False)
        .add_extension(x509.SubjectAlternativeName(list(_HOSTS)), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(signing, hashes.SHA256())
    )
    del signing
    _write_new(key_path, server.private_bytes(
        _PEM, serialization.PrivateFormat.PKCS8, serialization.BestAvailableEncryption(password),
    ))
    _write_new(cert_path, leaf.public_bytes(_PEM))
    _write_new(ca_path, ca.public_bytes(_PEM))


def _identity() -> tuple[Path, Path, bytes, bool]:
    """Return the certificate, key, key password and whether they are local."""
    cert, key = os.getenv("BASKET_TLS_CERT"), os.getenv("BASKET_TLS_KEY")
    if cert or key:
        if not cert or not key:
            raise CommandError("Set BASKET_TLS_CERT and BASKET_TLS_KEY together.")
        return Path(cert), Path(key), os.getenv("BASKET_TLS_KEY_PASSWORD", "").encode(), False

    folder = cert_directory()
    if folder.is_symlink() or folder.resolve() != folder.absolute():
        raise CommandError("Use a private TLS directory without links.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    ca_path, cert_path, key_path = paths = (
        folder / CA_NAME, folder / "localhost.crt", folder / "localhost.key"
    )
    if any(path.is_symlink() or (path.exists() and path.stat().st_nlink != 1) for path in paths):
        raise CommandError("Linked TLS files are not permitted.")
    password = hmac.new(
        settings.SECRET_KEY.encode(), b"BasketLab/local-https/server-key/v1", "sha256"
    ).hexdigest().encode("ascii")
    if not any(path.exists() for path in paths):
        _issue(ca_path, cert_path, key_path, password)
    elif not all(path.is_file() for path in paths):
        raise CommandError("Incomplete local TLS identity. Restore or move aside all three files.")
    return cert_path, key_path, password, True


def _check_dates(cert: x509.Certificate) -> None:
    """Reject a certificate outside its validity period."""
    if not cert.not_valid_before_utc <= datetime.now(timezone.utc) < cert.not_valid_after_utc:
        raise CommandError(
            "Certificate not valid now. Check the clock or renew the local certificate set."
        )


def _check_local(leaf: x509.Certificate, cert_path: Path, key_path: Path) -> None:
    """Check the actual CA and leaf on disk, even when reusing an earlier generation."""
    root_bytes = (cert_path.parent / CA_NAME).read_bytes()
    ca = x509.load_pem_x509_certificate(root_bytes)
    _check_dates(ca)
    ca.verify_directly_issued_by(ca)
    leaf.verify_directly_issued_by(ca)
    if (ca.public_bytes(_PEM) != root_bytes.replace(b"\r\n", b"\n")
            or leaf.public_bytes(_PEM) != cert_path.read_bytes().replace(b"\r\n", b"\n")
            or not key_path.read_bytes().startswith(b"-----BEGIN ENCRYPTED PRIVATE KEY-----")):
        raise CommandError("Unexpected contents in the local certificate files.")
    root_ext = ca.extensions.get_extension_for_class
    leaf_ext = leaf.extensions.get_extension_for_class
    limits = root_ext(x509.NameConstraints)
    if (root_ext(x509.BasicConstraints).value != x509.BasicConstraints(ca=True, path_length=0)
            or not root_ext(x509.KeyUsage).value.key_cert_sign
            or not limits.critical or limits.value != x509.NameConstraints(list(_PERMITTED), None)
            or leaf_ext(x509.BasicConstraints).value.ca
            or not leaf_ext(x509.KeyUsage).value.digital_signature
            or leaf_ext(x509.KeyUsage).value.key_cert_sign
            or list(leaf_ext(x509.ExtendedKeyUsage).value) != [ExtendedKeyUsageOID.SERVER_AUTH]
            or set(leaf_ext(x509.SubjectAlternativeName).value) != set(_HOSTS)):
        raise CommandError("The local certificates do not match the expected loopback profile.")


def prepare_tls() -> tuple[ssl.SSLContext, str, bool]:
    """Return a TLS server context, leaf fingerprint and whether the local CA is used."""
    try:
        cert_path, key_path, password, local = _identity()
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        _check_dates(cert)
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if not all(name in san for name in _HOSTS):
            raise CommandError("The TLS certificate must cover localhost and 127.0.0.1.")
        if local:
            _check_local(cert, cert_path, key_path)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.options |= ssl.OP_NO_COMPRESSION
        context.set_alpn_protocols(["http/1.1"])
        context.load_cert_chain(cert_path, key_path, password=password)
    except (OSError, ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm,
            x509.ExtensionNotFound, x509.DuplicateExtension) as exc:
        raise CommandError(
            "Cannot load the TLS identity. Check the matching certificate set, key password "
            "and directory permissions."
        ) from exc
    return context, cert.fingerprint(hashes.SHA256()).hex(":"), local
