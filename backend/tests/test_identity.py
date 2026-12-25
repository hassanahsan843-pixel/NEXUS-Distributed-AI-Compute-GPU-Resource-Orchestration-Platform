"""Rules of accounts and access tokens, without a database."""

import base64
import json
import time
from uuid import uuid4

import jwt
import pytest
from argon2 import PasswordHasher
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from nexus.identity.domain import RefreshToken, lock_seconds, password_problem
from nexus.identity.service import Passwords
from nexus.identity.tokens import Claims, Tokens
from nexus.platform.errors import NotAuthenticated, RateLimited, TokenExpired
from nexus.platform.ratelimit import Limit, RateLimiter, connect

KEY, OTHER = "1" * 64, "2" * 64
CLAIMS = Claims(uuid4(), uuid4(), uuid4())


def forge(key: str = KEY, header: dict[str, str] | None = None, **changes: object) -> str:
    """A token that is signed correctly, with some claims changed. None removes a claim."""
    payload = jwt.decode(Tokens(KEY).issue(CLAIMS), options={"verify_signature": False}) | changes
    kid = jwt.get_unverified_header(Tokens(KEY).issue(CLAIMS))["kid"]
    payload = {k: v for k, v in payload.items() if v is not None}
    signer = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(key))
    return jwt.encode(payload, signer, "EdDSA", headers=header or {"kid": kid})


def test_an_access_token_returns_its_claims() -> None:
    assert Tokens(KEY).read(Tokens(KEY).issue(CLAIMS)) == CLAIMS
    nobody = Claims(CLAIMS.user_id, CLAIMS.session_id, None)
    assert Tokens(KEY).read(Tokens(KEY).issue(nobody)) == nobody
    assert Tokens(KEY).read(forge()) == CLAIMS


def test_a_key_can_be_changed_while_tokens_are_in_use() -> None:
    old = Tokens(KEY).issue(CLAIMS)
    assert Tokens(OTHER, KEY).read(old) == CLAIMS
    assert Tokens(OTHER).read(Tokens(OTHER, KEY).issue(CLAIMS)) == CLAIMS
    with pytest.raises(NotAuthenticated):
        Tokens(OTHER).read(old)


def unsigned() -> str:
    parts = ({"alg": "none", "typ": "JWT", "kid": jwt.get_unverified_header(forge())["kid"]}, {"sub": "x"})
    return (
        ".".join(base64.urlsafe_b64encode(json.dumps(p).encode()).decode().rstrip("=") for p in parts) + "."
    )


@pytest.mark.parametrize(
    "token",
    [
        "",
        "x",
        "a.b.c",
        unsigned(),
        forge(OTHER),
        forge(header={"kid": "unknown"}),
        forge(header={"x": "no key ID"}),
        forge(aud="other"),
        forge(iss="other"),
        forge(sub="not an id"),
        forge(sid=None),
        forge(exp=None),
        forge()[:-6] + "AAAAAA",
        forge(iat=int(time.time()) + 3600),
    ],
)
def test_a_wrong_token_is_refused(token: str) -> None:
    with pytest.raises(NotAuthenticated) as error:
        Tokens(KEY).read(token)
    assert error.value.code == "NOT_AUTHENTICATED"


def test_an_expired_token_has_its_own_code() -> None:
    with pytest.raises(TokenExpired):
        Tokens(KEY).read(forge(exp=int(time.time()) - 10))


def test_a_lock_grows_and_ends() -> None:
    assert [lock_seconds(n) for n in (1, 4, 5, 6, 7, 8, 9, 10, 5000)] == [
        0,
        0,
        60,
        120,
        240,
        480,
        900,
        900,
        900,
    ]


@pytest.mark.parametrize(
    ("password", "accepted"),
    [("correct horse battery", True), ("aaaaaaaaaaaaaaaa", False), ("my-Engineer-2026", False)],
)
def test_easy_passwords_are_refused(password: str, accepted: bool) -> None:
    assert (password_problem(password, "engineer@aurora.example") is None) == accepted


async def test_an_unknown_account_costs_the_same_calculation(monkeypatch: pytest.MonkeyPatch) -> None:
    checked: list[str] = []
    real = PasswordHasher.verify

    def spy(self: PasswordHasher, stored: str, password: str) -> bool:
        checked.append(stored)
        return real(self, stored, password)

    monkeypatch.setattr(PasswordHasher, "verify", spy)
    passwords = Passwords()
    assert await passwords.verify(await passwords.hash("right"), "right")
    assert not await passwords.verify(None, "right")
    assert [c.split("$")[1:4] for c in checked] == [["argon2id", "v=19", "m=65536,t=3,p=4"]] * 2


def test_refresh_tokens() -> None:
    token = RefreshToken.new()
    assert RefreshToken.parse(str(token)) == token
    renewed = RefreshToken.new(token.family)
    assert renewed.family_hash == token.family_hash
    assert renewed.hash != token.hash
    assert token.secret not in repr(token)
    for wrong in ("", ".", "x", "x.", ".x", "x." + "y" * 300):
        assert RefreshToken.parse(wrong) is None


async def test_limits_without_redis_hold_per_process() -> None:
    limiter = RateLimiter(connect("redis://127.0.0.1:1/0"))
    login = Limit("login", 10, alone=3)
    for _ in range(3):
        await limiter.check(login, "a")
    with pytest.raises(RateLimited) as error:
        await limiter.check(login, "a")
    assert 1 <= int(error.value.headers["Retry-After"]) <= 20
    await limiter.check(login, "b")
    await limiter.close()


async def test_a_burst_is_smaller_than_a_minute() -> None:
    limiter = RateLimiter(connect("redis://127.0.0.1:1/0"))
    for _ in range(3):
        await limiter.check(Limit("jobs", 30, burst=3), "a")
    with pytest.raises(RateLimited) as error:
        await limiter.check(Limit("jobs", 30, burst=3), "a")
    assert error.value.headers["Retry-After"] in ("1", "2")
    await limiter.close()


async def test_many_callers_without_redis_do_not_fill_the_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("nexus.platform.ratelimit.MOST", 5)
    limiter = RateLimiter(connect("redis://127.0.0.1:1/0"))
    for n in range(5):
        await limiter.check(Limit("x", 10), str(n))
    with pytest.raises(RateLimited):
        await limiter.check(Limit("x", 10), "one more")
    await limiter.close()
