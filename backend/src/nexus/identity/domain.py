"""Rules for passwords, lockout and refresh tokens. No input or output."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import timedelta

from nexus.platform.errors import NotAuthenticated

ACCESS_SECONDS = 600
SESSION_IDLE = timedelta(days=7)  # each refresh moves the end, up to
SESSION_LONGEST = timedelta(days=30)  # after the login
FREE_ATTEMPTS = 4


class InvalidCredentials(NotAuthenticated):
    """One answer for every reason, so that nobody learns which accounts exist or are locked."""

    code = "INVALID_CREDENTIALS"
    title = "Email or password is wrong"

    def __init__(self) -> None:
        super().__init__("After several wrong passwords an account is locked for up to 15 minutes")


def lock_seconds(failures: int) -> int:
    """1 minute after the fifth wrong password in a row, then twice as long each time, at most 15 minutes."""
    return 0 if failures <= FREE_ATTEMPTS else int(min(60 * 2 ** min(failures - FREE_ATTEMPTS - 1, 10), 900))


def password_problem(password: str, email: str) -> str | None:
    """The length is checked before. This refuses what a guesser tries first."""
    name = email.partition("@")[0].lower()
    if len(set(password)) < 5:
        return "Use at least 5 different characters"
    if len(name) >= 4 and name in password.lower():
        return "Do not use your email address"
    return None


@dataclass(frozen=True, slots=True)
class RefreshToken:
    """`family.secret`. The family stays the same for the whole session, the secret is replaced at each use.

    So a token of the right family with a wrong secret was valid once: somebody kept a copy.
    """

    family: str
    secret: str

    @classmethod
    def new(cls, family: str | None = None) -> "RefreshToken":
        return cls(family or secrets.token_urlsafe(32), secrets.token_urlsafe(32))

    @classmethod
    def parse(cls, value: str) -> "RefreshToken | None":
        family, _, secret = value.partition(".")
        return cls(family, secret) if family and secret and len(value) < 200 else None

    @property
    def family_hash(self) -> bytes:
        return hashlib.sha256(self.family.encode()).digest()

    @property
    def hash(self) -> bytes:
        return hashlib.sha256(str(self).encode()).digest()

    def __str__(self) -> str:
        return f"{self.family}.{self.secret}"

    def __repr__(self) -> str:
        return "RefreshToken(hidden)"
