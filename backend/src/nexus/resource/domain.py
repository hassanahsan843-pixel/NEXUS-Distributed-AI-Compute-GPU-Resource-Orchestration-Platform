"""Rules for bootstrap tokens and events of nodes. No input or output."""

import hashlib
import secrets
from datetime import timedelta
from uuid import UUID

from nexus.platform.events import EventData

TOKEN_LIFE = timedelta(hours=1)


class NodeRegistered(EventData, type="node.registered.v1", topic="nexus.nodes"):
    pool_id: UUID
    hostname: str
    simulated: bool
    cpu_total_millis: int
    memory_total_bytes: int


def new_token() -> str:
    return f"nxb_{secrets.token_urlsafe(32)}"


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
