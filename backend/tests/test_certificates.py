"""The private CA of the agents, without a database."""

import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from nexus.main_ca import run
from nexus.resource import certificates
from nexus.resource.certificates import CertificateAuthority, create_authority, peer_of, request_key


def request(key: ec.EllipticCurvePrivateKey | rsa.RSAPrivateKey, name: str = "x") -> bytes:
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    csr = x509.CertificateSigningRequestBuilder().subject_name(subject).sign(key, SHA256())
    return csr.public_bytes(Encoding.PEM)


def test_a_node_certificate_names_its_node_and_only_allows_a_client() -> None:
    authority, node = CertificateAuthority(*create_authority()), uuid4()
    key = ec.generate_private_key(ec.SECP256R1())
    issued = authority.node(node, request_key(request(key, name=str(uuid4()))))  # the wish is ignored
    leaf, ca = x509.load_pem_x509_certificates(issued.chain)
    leaf.verify_directly_issued_by(ca)
    assert leaf.public_key() == key.public_key()
    usage = leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(usage) == [ExtendedKeyUsageOID.CLIENT_AUTH]
    assert not leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    peer = peer_of(issued.chain)
    assert peer is not None
    assert (peer.node_id, peer.serial, peer.not_after) == (node, issued.serial, issued.not_after)
    assert timedelta(hours=23) < issued.not_after - datetime.now(UTC) <= timedelta(hours=24)


def test_a_server_certificate_is_no_node() -> None:
    authority = CertificateAuthority(*create_authority())
    _, issued = authority.server(["localhost", "10.1.2.3"])
    leaf = x509.load_pem_x509_certificate(issued.chain)
    names = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.DNSName) == ["localhost"]
    assert [str(a) for a in names.get_values_for_type(x509.IPAddress)] == ["10.1.2.3"]
    assert peer_of(issued.chain) is None


@pytest.mark.parametrize("kind", ["rsa", "other curve", "no request", "empty"])
def test_unsuitable_requests_are_refused(kind: str) -> None:
    wrong: dict[str, Callable[[], bytes]] = {
        "rsa": lambda: request(rsa.generate_private_key(65537, 2048)),
        "other curve": lambda: request(ec.generate_private_key(ec.SECP384R1())),
        "no request": lambda: create_authority()[0],
        "empty": lambda: b"",
    }
    with pytest.raises(ValueError, match=r"request|ECDSA"):
        request_key(wrong[kind]())


def test_a_request_needs_the_private_key_of_its_public_key() -> None:
    good = x509.load_pem_x509_csr(request(ec.generate_private_key(ec.SECP256R1())))
    der = bytearray(good.public_bytes(Encoding.DER))
    der[-1] ^= 1  # the end of the signature; the form stays correct
    changed = x509.load_der_x509_csr(bytes(der))
    assert changed.public_key() == good.public_key()
    with pytest.raises(ValueError, match="signature"):
        request_key(changed.public_bytes(Encoding.PEM))


def test_unsuitable_authorities_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    (one, key), (_, other) = create_authority(), create_authority()
    for certificate, private, reason in ((one, other, "belong"), (b"x", key, "PEM"), (one, b"x", "PEM")):
        with pytest.raises(ValueError, match=reason):
            CertificateAuthority(certificate, private)
    monkeypatch.setattr(certificates, "AUTHORITY_LIFE", timedelta(seconds=-1))
    with pytest.raises(ValueError, match="expired"):
        CertificateAuthority(*create_authority())


def test_no_certificate_outlives_the_authority(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(certificates, "AUTHORITY_LIFE", timedelta(hours=1))
    authority = CertificateAuthority(*create_authority())
    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    assert authority.node(uuid4(), key).not_after == authority.not_after


def test_during_a_change_the_chain_brings_both_authorities() -> None:
    (new, key), (old, _) = create_authority(), create_authority()
    chain = (
        CertificateAuthority(new + old, key)
        .node(uuid4(), ec.generate_private_key(ec.SECP256R1()).public_key())
        .chain
    )
    leaf, first, second = x509.load_pem_x509_certificates(chain)
    leaf.verify_directly_issued_by(first)
    assert second == x509.load_pem_x509_certificate(old)


def test_the_command_creates_the_authority_once(tmp_path: Path) -> None:
    assert "created" in run(tmp_path)
    before = [(tmp_path / name).read_bytes() for name in ("ca.crt", "ca.key")]
    assert "exists already" in run(tmp_path)
    assert [(tmp_path / name).read_bytes() for name in ("ca.crt", "ca.key")] == before
    if sys.platform != "win32":
        assert (tmp_path / "ca.key").stat().st_mode & 0o077 == 0
    (tmp_path / "ca.crt").unlink()
    with pytest.raises(SystemExit, match="without its certificate"):
        run(tmp_path)
    assert (tmp_path / "ca.key").read_bytes() == before[1]


def test_the_api_does_not_start_without_its_authority(tmp_path: Path) -> None:
    address = "postgresql+asyncpg://u:long-enough@127.0.0.1:1/nexus"
    values = {
        "NEXUS_DATABASE_URL": address,
        "NEXUS_DATABASE_DIRECT_URL": address,
        "NEXUS_REDIS_URL": "redis://127.0.0.1:1/0",
        "NEXUS_JWT_PRIVATE_KEY": "1" * 64,
        "NEXUS_AGENT_CA_FILE": str(tmp_path / "ca.crt"),
        "NEXUS_AGENT_CA_KEY_FILE": str(tmp_path / "ca.key"),
        "PYTHONPATH": str(Path(__file__).parents[1] / "src"),
    }
    command = [sys.executable, "-m", "nexus.main_api"]
    done = subprocess.run(command, env=values, capture_output=True, text=True, timeout=30)
    assert (done.returncode, "cannot read" in done.stderr, "Traceback" in done.stderr) == (2, True, False)
