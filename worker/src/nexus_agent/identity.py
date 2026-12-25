"""Key and certificate of this node. The key is created here and never leaves the machine."""

import fcntl
import logging
import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)
from cryptography.x509.oid import NameOID

log = logging.getLogger(__name__)
_CERTIFICATE = b"-----BEGIN CERTIFICATE-----"


@dataclass(frozen=True, slots=True)
class Identity:
    key: bytes
    chain: bytes  # the certificate of the node, then all authorities that are trusted
    node_id: str
    not_after: datetime
    renew_at: datetime

    @classmethod
    def of(cls, key: bytes, chain: bytes) -> "Identity":
        """ValueError if the parts are damaged or do not belong together."""
        own = x509.load_pem_x509_certificates(chain)[0]
        if load_pem_private_key(key, None).public_key() != own.public_key():
            raise ValueError("the certificate belongs to another key")
        [name] = own.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
        start, end = own.not_valid_before_utc, own.not_valid_after_utc
        return cls(key, chain, str(name.value), end, end - (end - start) / 3)

    @property
    def authorities(self) -> bytes:
        return b"".join(_CERTIFICATE + part for part in self.chain.split(_CERTIFICATE)[2:])

    @property
    def expired(self) -> bool:
        return datetime.now(UTC) >= self.not_after


def new_request() -> tuple[bytes, bytes]:
    """A new key and the request to sign it. The control plane decides the name in the certificate."""
    key = ec.generate_private_key(ec.SECP256R1())
    request = x509.CertificateSigningRequestBuilder().subject_name(x509.Name([])).sign(key, SHA256())
    pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    return pem, request.public_bytes(Encoding.PEM)


class Store:
    """One file for key and certificate, replaced as a whole, so that a crash cannot leave half a pair."""

    def __init__(self, folder: Path) -> None:
        self._file, self._folder = folder / "node.pem", folder
        self._lock = os.open(folder / "lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(self._lock)
            raise ValueError(f"another agent already uses {folder}") from None

    def close(self) -> None:
        os.close(self._lock)

    def load(self) -> Identity | None:
        try:
            key, found, chain = self._file.read_bytes().partition(_CERTIFICATE)
        except FileNotFoundError:
            return None
        try:
            return Identity.of(key, found + chain)
        except (ValueError, TypeError) as error:
            log.error("the stored identity is damaged", extra={"reason": str(error)})
            return None

    def save(self, identity: Identity) -> None:
        new = self._folder / "node.pem.new"
        with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as file:
            file.write(identity.key + identity.chain)
            file.flush()
            os.fsync(file.fileno())
        new.replace(self._file)
        folder = os.open(self._folder, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
