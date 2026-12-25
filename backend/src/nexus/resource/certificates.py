"""The private certificate authority of the agents.

A node certificate is valid only for a client, that of the control plane only for a server. So a stolen node
certificate cannot pretend to be the control plane.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from pathlib import Path
from uuid import UUID

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    load_pem_private_key,
)
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

AUTHORITY_LIFE = timedelta(days=730)  # replaced every year, so that old and new are valid together
NODE_LIFE = timedelta(hours=24)
SERVER_LIFE = timedelta(days=30)
SKEW = timedelta(minutes=5)  # the clock of a node may be behind
NODE = "urn:nexus:node:"


@dataclass(frozen=True, slots=True)
class Issued:
    chain: bytes  # the certificate, then every authority that is trusted
    serial: str
    not_after: datetime


@dataclass(frozen=True, slots=True)
class Peer:
    """The owner of a client certificate that TLS has verified."""

    node_id: UUID
    serial: str
    not_after: datetime


def _name(value: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, value)])


def _pem(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())


def _usage(*, authority: bool) -> x509.KeyUsage:
    return x509.KeyUsage(
        digital_signature=not authority,
        content_commitment=False,
        key_encipherment=False,
        data_encipherment=False,
        key_agreement=False,
        key_cert_sign=authority,
        crl_sign=authority,
        encipher_only=False,
        decipher_only=False,
    )


def create_authority() -> tuple[bytes, bytes]:
    """Certificate and key of a new authority."""
    key, now = ec.generate_private_key(ec.SECP256R1()), datetime.now(UTC)
    name = _name(f"NEXUS agents {now:%Y-%m-%d}")
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - SKEW)
        .not_valid_after(now + AUTHORITY_LIFE)
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(_usage(authority=True), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, SHA256())
    )
    return certificate.public_bytes(Encoding.PEM), _pem(key)


def request_key(request: bytes) -> ec.EllipticCurvePublicKey:
    """The public key of a signing request. The rest is ignored: the server decides the identity."""
    try:
        csr = x509.load_pem_x509_csr(request)
        key = csr.public_key()
        valid = csr.is_signature_valid
    except (ValueError, TypeError, InvalidSignature) as error:
        raise ValueError("not a certificate signing request in PEM form") from error
    if not valid:
        raise ValueError("the signature of the request is wrong")
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("the key must be of type ECDSA P-256")
    return key


def peer_of(certificate: bytes) -> Peer | None:
    """None for a certificate that belongs to no node."""
    found = x509.load_pem_x509_certificate(certificate)
    try:
        names = found.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        [uri] = names.get_values_for_type(x509.UniformResourceIdentifier)
        node = UUID(uri.removeprefix(NODE)) if uri.startswith(NODE) else None
    except (x509.ExtensionNotFound, ValueError):
        return None
    return Peer(node, f"{found.serial_number:x}", found.not_valid_after_utc) if node else None


class CertificateAuthority:
    def __init__(self, certificates: bytes, key: bytes) -> None:
        """The first certificate belongs to the key and issues. The others are trusted during a change."""
        try:
            self._trusted = x509.load_pem_x509_certificates(certificates)
            private = load_pem_private_key(key, None)
        except (ValueError, TypeError) as error:
            raise ValueError("the agent CA files are not in PEM form") from error
        self._certificate = self._trusted[0]
        if not isinstance(private, ec.EllipticCurvePrivateKey):
            raise ValueError("the key of the agent CA must be of type ECDSA")
        if private.public_key() != self._certificate.public_key():
            raise ValueError("the key of the agent CA does not belong to its first certificate")
        if self.not_after <= datetime.now(UTC):
            raise ValueError("the certificate of the agent CA has expired")
        self._key = private

    @classmethod
    def load(cls, certificates: Path, key: Path) -> "CertificateAuthority":
        try:
            return cls(certificates.read_bytes(), key.read_bytes())
        except OSError as error:
            raise ValueError(f"cannot read {error.filename}: {error.strerror}") from error

    @property
    def not_after(self) -> datetime:
        return self._certificate.not_valid_after_utc

    @property
    def bundle(self) -> bytes:
        return b"".join(c.public_bytes(Encoding.PEM) for c in self._trusted)

    def node(self, node_id: UUID, key: ec.EllipticCurvePublicKey) -> Issued:
        name = x509.UniformResourceIdentifier(f"{NODE}{node_id}")
        return self._issue(str(node_id), [name], key, NODE_LIFE, ExtendedKeyUsageOID.CLIENT_AUTH)

    def server(self, names: Sequence[str]) -> tuple[bytes, Issued]:
        """Key and certificate of the control plane, under all names by which agents reach it."""
        key = ec.generate_private_key(ec.SECP256R1())
        alternatives = [_alternative(name) for name in names]
        issued = self._issue(
            "nexus", alternatives, key.public_key(), SERVER_LIFE, ExtendedKeyUsageOID.SERVER_AUTH
        )
        return _pem(key), issued

    def _issue(
        self,
        name: str,
        alternatives: Sequence[x509.GeneralName],
        key: ec.EllipticCurvePublicKey,
        life: timedelta,
        purpose: x509.ObjectIdentifier,
    ) -> Issued:
        now, issuer = datetime.now(UTC).replace(microsecond=0), self._certificate
        end = min(now + life, self.not_after)
        certificate = (
            x509.CertificateBuilder()
            .subject_name(_name(name))
            .issuer_name(issuer.subject)
            .public_key(key)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - SKEW)
            .not_valid_after(end)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(_usage(authority=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([purpose]), critical=False)
            .add_extension(x509.SubjectAlternativeName(alternatives), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self._key.public_key()), critical=False
            )
            .sign(self._key, SHA256())
        )
        chain = certificate.public_bytes(Encoding.PEM) + self.bundle
        return Issued(chain, f"{certificate.serial_number:x}", end)


def _alternative(name: str) -> x509.GeneralName:
    try:
        return x509.IPAddress(ip_address(name))
    except ValueError:
        return x509.DNSName(name)
