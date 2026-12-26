"""Rules for passwords, lockout, refresh tokens and API keys. No input or output."""

import hashlib
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from nexus.platform.errors import NotAuthenticated

ACCESS_SECONDS = 600
SESSION_IDLE = timedelta(days=7)  # each refresh moves the end, up to
SESSION_LONGEST = timedelta(days=30)  # after the login
# A browser that reloads a page twice sends the same refresh token twice. For this long that is no theft.
REFRESH_REPEAT = timedelta(seconds=10)
FREE_ATTEMPTS = 4
_API_KEY = re.compile(r"(nxk_[0-9a-f]{12})_([0-9a-f]{64})")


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


@dataclass(frozen=True, slots=True)
class ApiKey:
    """`nxk_<id>_<secret>`. Secret scanners find it by its beginning; lists show only `nxk_<id>`."""

    prefix: str
    secret: str

    @classmethod
    def new(cls) -> "ApiKey":
        return cls(f"nxk_{secrets.token_hex(6)}", secrets.token_hex(32))

    @classmethod
    def parse(cls, value: str) -> "ApiKey | None":
        match = _API_KEY.fullmatch(value)
        return cls(match[1], match[2]) if match else None

    @property
    def hash(self) -> bytes:
        """Without salt or a slow function: nobody can guess 256 random bits."""
        return hashlib.sha256(str(self).encode()).digest()

    def __str__(self) -> str:
        return f"{self.prefix}_{self.secret}"

    def __repr__(self) -> str:
        return "ApiKey(hidden)"
