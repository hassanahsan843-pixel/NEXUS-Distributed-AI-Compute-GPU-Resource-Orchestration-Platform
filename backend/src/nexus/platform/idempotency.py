"""Repeatable requests: the same Idempotency-Key gives the same answer for 24 hours (API guide, section 2)."""

import hashlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError

from nexus.platform.errors import IdempotencyMismatch, RequestInProgress
from nexus.platform.uow import Transaction, sqlstate

LOCK_NOT_AVAILABLE = "55P03"


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    body: Any
    replayed: bool = False


# A key that is too old counts as unused. This waits while another transaction holds the same key.
_CLAIM = text(
    "INSERT INTO nexus.idempotency_keys AS k (org_id, user_id, endpoint, key, request_hash)"
    " VALUES (:org, :user, :endpoint, :key, :hash) ON CONFLICT (org_id, user_id, endpoint, key) DO UPDATE SET"
    " request_hash = excluded.request_hash, response_status = NULL, response_body = NULL, created_at = now()"
    " WHERE k.created_at < now() - interval '24 hours' RETURNING true"
)
_READ = text(
    "SELECT request_hash, response_status, response_body FROM nexus.idempotency_keys"
    " WHERE org_id = :org AND user_id = :user AND endpoint = :endpoint AND key = :key"
).columns(response_body=JSONB)
_STORE = text(
    "UPDATE nexus.idempotency_keys"
    " SET response_status = :status, response_body = CAST(CAST(:body AS text) AS jsonb)"
    " WHERE org_id = :org AND user_id = :user AND endpoint = :endpoint AND key = :key"
)


def request_hash(body: Any) -> bytes:
    """The order of the fields and the spaces between them do not matter."""
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).digest()


async def once(
    tx: Transaction, *, key: str, endpoint: str, request: Any, work: Callable[[], Awaitable[Reply]]
) -> Reply:
    """Does the work, or returns the stored answer of the first time.

    Key, answer and change are saved in one transaction, so a failed request can be repeated with its key.
    The body is stored as it is: an answer with a secret that is shown only once must not pass through here.
    """
    if tx.actor.org_id is None or tx.actor.user_id is None:
        raise ValueError("a key belongs to a user in an organization")
    row = {"org": tx.actor.org_id, "user": tx.actor.user_id, "endpoint": endpoint, "key": key}
    wanted = request_hash(request)
    try:
        claimed = (await tx.connection.execute(_CLAIM, row | {"hash": wanted})).scalar()
    except DBAPIError as error:
        if sqlstate(error) == LOCK_NOT_AVAILABLE:
            raise RequestInProgress from None
        raise
    if not claimed:
        stored = (await tx.connection.execute(_READ, row)).one()
        if stored.request_hash != wanted:
            raise IdempotencyMismatch
        return Reply(stored.response_status, stored.response_body, replayed=True)
    reply = await work()
    await tx.connection.execute(_STORE, row | {"status": reply.status, "body": json.dumps(reply.body)})
    return reply
