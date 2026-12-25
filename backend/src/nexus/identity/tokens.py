"""Access tokens: signed with Ed25519, valid for 10 minutes. They say who calls, never what is allowed."""

import hashlib
import time
from dataclasses import dataclass
from uuid import UUID

import jwt
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from nexus.identity.domain import ACCESS_SECONDS
from nexus.platform.errors import NotAuthenticated, TokenExpired

ISSUER, AUDIENCE = "nexus", "nexus-api"


@dataclass(frozen=True, slots=True)
class Claims:
    user_id: UUID
    session_id: UUID
    org_id: UUID | None


def _key_id(key: Ed25519PublicKey) -> str:
    return hashlib.sha256(key.public_bytes_raw()).hexdigest()[:16]


class Tokens:
    def __init__(self, private_key: str, previous_key: str | None = None) -> None:
        keys = [
            Ed25519PrivateKey.from_private_bytes(bytes.fromhex(k)) for k in (private_key, previous_key) if k
        ]
        self._signing = keys[0]
        self._accepted = {_key_id(k.public_key()): k.public_key() for k in keys}
        self._key_id = _key_id(self._signing.public_key())

    def issue(self, claims: Claims) -> str:
        now = int(time.time())
        payload = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": str(claims.user_id),
            "sid": str(claims.session_id),
            "iat": now,
            "exp": now + ACCESS_SECONDS,
        }
        if claims.org_id:
            payload["org"] = str(claims.org_id)
        return jwt.encode(payload, self._signing, "EdDSA", headers={"kid": self._key_id})

    def read(self, token: str) -> Claims:
        try:
            key = self._accepted[jwt.get_unverified_header(token)["kid"]]
            payload = jwt.decode(
                token,
                key,
                algorithms=["EdDSA"],
                audience=AUDIENCE,
                issuer=ISSUER,
                leeway=5,  # clocks of two machines
                options={"require": ["exp", "iat", "sub", "sid"]},
            )
            org = payload.get("org")
            return Claims(UUID(payload["sub"]), UUID(payload["sid"]), UUID(org) if org else None)
        except jwt.ExpiredSignatureError:
            raise TokenExpired from None
        except (jwt.InvalidTokenError, KeyError, ValueError, TypeError, AttributeError):
            raise NotAuthenticated("The access token is not valid") from None
