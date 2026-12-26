"""Live updates over a WebSocket (API guide, section 7).

A browser cannot send a header with a WebSocket, so it gets a ticket over the normal API first. The ticket is
in the address, works once and only for 30 seconds. What goes over the connection are hints without content;
the client then asks the API, where every permission is checked as always.
"""

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, FastAPI, WebSocket
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from starlette.websockets import WebSocketDisconnect, WebSocketState

from nexus.identity.service import Identity
from nexus.platform.errors import (
    NexusError,
    NotAuthenticated,
    NotFound,
    NotPermitted,
    NotReady,
    OrganizationRequired,
    RateLimited,
)
from nexus.platform.http import Caller, Principal, needs, problems
from nexus.platform.live import CHANNEL, Hint
from nexus.platform.logging import log_context
from nexus.platform.ratelimit import Limit, RateLimiter, connect

log = logging.getLogger(__name__)
TICKET = timedelta(seconds=30)
RECHECK = 60.0  # seconds between two checks of all permissions of a connection
ALIVE = 20.0  # after this long without a message there is an empty one, so a client notices a dead connection
MOST_WAITING = 1_000  # messages for a client that does not read them
MOST_TOPICS = 100
MOST_CONNECTIONS = 30  # of one person and process: every tab has one
MESSAGES = Limit("live-messages", 120)
_TOPIC = re.compile(r"cluster|jobs|(job|node):([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})")

ENDED, MALFORMED, OVERLOADED, BROKEN = 4401, 1008, 1013, 1011
Allowed = Callable[[Principal, UUID], Awaitable[object]]  # raises an error if the caller may not see it


class WsTicket(BaseModel):
    ticket: str
    expires_at: datetime


class _Wish(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["subscribe", "unsubscribe"]
    topics: list[str] = Field(min_length=1, max_length=MOST_TOPICS)


class Tickets:
    """In Redis, because another api process may get the connection. Only a hash of each is stored."""

    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    @staticmethod
    def _key(ticket: str) -> str:
        return "nexus:ticket:" + hashlib.sha256(ticket.encode()).hexdigest()

    async def issue(self, caller: Principal) -> WsTicket:
        ticket, ends = secrets.token_urlsafe(32), datetime.now(UTC) + TICKET
        content = {
            "user": str(caller.user_id),
            "session": str(caller.session),
            "org": caller.org_id and str(caller.org_id),
            # A Super Admin chose the organization and is no member of it.
            "chosen": caller.is_super_admin and not caller.assignments,
        }
        try:
            await self._redis.set(self._key(ticket), json.dumps(content), px=TICKET)
        except (RedisError, OSError, TimeoutError):
            raise NotReady("Live updates are not available at the moment") from None
        return WsTicket(ticket=ticket, expires_at=ends)

    async def redeem(self, ticket: str) -> Principal:
        """The person as of the ticket. What they may do now is asked separately."""
        try:
            found = await self._redis.getdel(self._key(ticket))
        except (RedisError, OSError, TimeoutError):
            raise NotReady from None
        if not found:
            raise NotAuthenticated("The ticket was used already, or it is too old")
        content = json.loads(found)
        org = content["org"]
        return Principal(
            UUID(content["user"]),
            UUID(content["session"]),
            UUID(org) if org else None,
            content["chosen"],
            False,
        )


class Connection:
    def __init__(self, caller: Principal) -> None:
        self.caller, self.topics = caller, set[str]()
        self.wake, self.ended = asyncio.Event(), asyncio.Event()
        self.code = 1000
        self._answers: list[dict[str, Any]] = []
        self._changes: dict[tuple[str, str], dict[str, Any]] = {}

    def end(self, code: int) -> None:
        if not self.ended.is_set():
            self.code = code
            self.ended.set()

    def answer(self, message: dict[str, Any]) -> None:
        self._answers.append(message)
        self._added()

    def offer(self, hint: Hint) -> None:
        for topic, id_ in self._topics_of(hint):
            message: dict[str, Any] = {"topic": topic, "type": "changed", "entity": hint.entity}
            if id_:
                message |= {"id": id_, "version": hint.version}
            # Only the newest hint about one thing is worth sending.
            about = (topic, id_ or hint.entity)
            self._changes.pop(about, None)
            self._changes[about] = message
            self._added()

    def _topics_of(self, hint: Hint) -> list[tuple[str, str | None]]:
        if hint.entity == "job":
            allowed = hint.org is not None and hint.org == self.caller.org_id
            if not allowed or not self.caller.scope("job:read").covers(hint.team):
                return []
            possible: list[tuple[str, str | None]] = [
                ("jobs", str(hint.id)),
                (f"job:{hint.key}", str(hint.id)),
            ]
        else:
            # Everybody who watches the cluster gets this, also if the node belongs to another organization.
            # So it does not say which one it is. Who watches one node was allowed to.
            possible = [("cluster", None), (f"node:{hint.key}", str(hint.id))]
        return [entry for entry in possible if entry[0] in self.topics]

    def _added(self) -> None:
        if len(self._answers) + len(self._changes) >= MOST_WAITING:
            self.end(OVERLOADED)
        self.wake.set()

    def take(self) -> list[dict[str, Any]]:
        self.wake.clear()
        waiting = [*self._answers, *self._changes.values()]
        self._answers, self._changes = [], {}
        return waiting


class Hub:
    """Hears the hints from Redis and gives them to the connections of this process."""

    def __init__(self, url: str) -> None:
        self._url = url
        self._connections: set[Connection] = set()
        self._per_person: Counter[UUID] = Counter()
        self._listener: asyncio.Task[None] | None = None
        self.hears = False

    def start(self) -> None:
        self._listener = asyncio.create_task(self._listen(), name="live")

    async def stop(self) -> None:
        if self._listener:
            self._listener.cancel()
            await asyncio.gather(self._listener, return_exceptions=True)
        self._end_all()

    def add(self, connection: Connection) -> None:
        if not self.hears:  # hints could be missed without anybody noticing
            raise NotReady
        person = connection.caller.user_id
        if self._per_person[person] >= MOST_CONNECTIONS:
            raise RateLimited(60)
        self._per_person[person] += 1
        self._connections.add(connection)

    def remove(self, connection: Connection) -> None:
        if connection in self._connections:
            self._connections.remove(connection)
            self._per_person -= Counter({connection.caller.user_id: 1})  # forgets those with none left

    def _end_all(self) -> None:
        for connection in self._connections:
            connection.end(OVERLOADED)

    async def _listen(self) -> None:
        # Not the client of the limits: this one waits for messages, which that one gives up after 0.3 s.
        redis = Redis.from_url(self._url, socket_connect_timeout=1, retry=Retry(NoBackoff(), 0))
        told = False
        try:
            while True:
                try:
                    await self._hear(redis)
                except (RedisError, OSError, TimeoutError) as error:
                    if self.hears or not told:
                        log.warning(
                            "Redis is away, no live updates until it is back",
                            extra={"error": type(error).__name__},
                        )
                        told = True
                except Exception:
                    log.exception("live updates failed")
                # What happened in between is lost. The clients come back and read everything again.
                self.hears = False
                self._end_all()
                await asyncio.sleep(1)
        finally:
            self.hears = False
            await redis.aclose()

    async def _hear(self, redis: Redis) -> None:
        async with redis.pubsub() as channel:
            await channel.subscribe(CHANNEL)
            asked = False
            while True:
                message = await channel.get_message(timeout=5)
                if message is None:
                    if asked:
                        raise TimeoutError
                    await channel.ping()  # a broken connection can look like a quiet one
                    asked = True
                    continue
                asked = False
                if message["type"] == "subscribe":
                    self.hears = True
                    log.info("live updates are on")
                elif message["type"] == "message":
                    try:
                        hint = Hint.load(message["data"])
                    except (ValueError, KeyError, TypeError):
                        log.warning("a hint could not be read")
                        continue
                    for connection in self._connections:
                        connection.offer(hint)


class Live:
    def __init__(
        self, identity: Identity, limiter: RateLimiter, url: str, allowed: dict[str, Allowed]
    ) -> None:
        self._identity, self._limiter, self._allowed = identity, limiter, allowed
        self._redis = connect(url)
        self._tickets, self.hub = Tickets(self._redis), Hub(url)

    def start(self) -> None:
        self.hub.start()

    async def stop(self) -> None:
        await self.hub.stop()
        await self._redis.aclose()

    def install(self, app: FastAPI, api: APIRouter, prefix: str) -> None:
        @api.post(
            "/ws-tickets",
            status_code=201,
            tags=["Auth"],
            operation_id="createWsTicket",
            openapi_extra=needs("self"),
            summary="Create a single-use ticket for the WebSocket",
            responses=problems(401, 403, 429, 503),
        )
        async def ticket(caller: Caller) -> WsTicket:
            return await self._tickets.issue(caller)

        # Outside of the router: its guard asks for a token, which a WebSocket cannot have.
        app.add_api_websocket_route(f"{prefix}/ws", self._connect)

    async def _connect(self, socket: WebSocket, ticket: str = "") -> None:
        with log_context(trace_id=secrets.token_hex(16)):
            try:
                caller = await self._identity.again(await self._tickets.redeem(ticket))
                connection = Connection(caller)
                self.hub.add(connection)
            except NexusError as error:
                log.info("live connection refused", extra={"code": error.code})
                await socket.close(ENDED)  # before it was accepted, this is an answer 403
                return
            began = time.monotonic()
            with log_context(org_id=str(caller.org_id) if caller.org_id else None):
                try:
                    await socket.accept()
                    await self._serve(socket, connection)
                finally:
                    self.hub.remove(connection)
                    seconds = round(time.monotonic() - began, 1)
                    log.info("live connection ended", extra={"code": connection.code, "seconds": seconds})

    async def _serve(self, socket: WebSocket, connection: Connection) -> None:
        """Until the first of these ends: reading, writing, checking, or an order to stop."""
        parts = [
            asyncio.create_task(work)
            for work in (
                self._read(socket, connection),
                self._write(socket, connection),
                self._watch(connection),
                connection.ended.wait(),
            )
        ]
        try:
            await asyncio.wait(parts, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for part in parts:
                part.cancel()
            results = await asyncio.gather(*parts, return_exceptions=True)
        for result in results:
            if isinstance(result, WebSocketDisconnect):
                connection.end(result.code)
            elif isinstance(result, NotAuthenticated):
                connection.end(ENDED)
            elif isinstance(result, RateLimited):
                connection.end(MALFORMED)
            elif isinstance(result, Exception):
                log.error("live connection failed", exc_info=result)
                connection.end(BROKEN)
        if WebSocketState.DISCONNECTED not in (socket.client_state, socket.application_state):
            with suppress(Exception):  # a client that does not read may also not take this
                async with asyncio.timeout(1):
                    await socket.close(connection.code)

    async def _read(self, socket: WebSocket, connection: Connection) -> None:
        while True:
            message = await socket.receive()
            if message["type"] == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code", 1000))
            await self._limiter.check(MESSAGES, str(connection.caller.user_id))
            try:
                wish = _Wish.model_validate_json(message.get("text") or "")
            except ValidationError:
                connection.end(MALFORMED)
                return
            if wish.op == "unsubscribe":
                connection.topics.difference_update(wish.topics)
                continue
            connection.caller = await self._identity.again(connection.caller)
            agreed = [topic for topic in dict.fromkeys(wish.topics) if await self._may(connection, topic)]
            # From this answer on nothing is missed, so the client reads the present state after it.
            if agreed:
                connection.answer({"type": "subscribed", "topics": agreed})

    async def _may(self, connection: Connection, topic: str) -> bool:
        """Adds the topic, or removes it and tells why."""
        try:
            if topic not in connection.topics and len(connection.topics) >= MOST_TOPICS:
                raise NotPermitted
            await self._check(connection.caller, topic)
        except (NotFound, NotPermitted, OrganizationRequired) as error:
            connection.topics.discard(topic)
            connection.answer({"type": "refused", "topic": topic[:64], "code": error.code})
            return False
        connection.topics.add(topic)
        return True

    async def _check(self, caller: Principal, topic: str) -> None:
        found = _TOPIC.fullmatch(topic)
        if found is None:
            raise NotFound
        if found[2]:
            await self._allowed[found[1]](caller, UUID(found[2]))
        permission = "job:read" if topic.startswith("job") else "node:read"
        if not caller.organization or not caller.scope(permission):
            raise NotPermitted

    async def _watch(self, connection: Connection) -> None:
        """TC-SEC-21: a role or a session that ended has to end here, too."""
        while True:
            await asyncio.sleep(RECHECK)
            connection.caller = await self._identity.again(connection.caller)
            for topic in list(connection.topics):
                await self._may(connection, topic)

    async def _write(self, socket: WebSocket, connection: Connection) -> None:
        while True:
            with suppress(TimeoutError):
                async with asyncio.timeout(ALIVE):
                    await connection.wake.wait()
            for message in connection.take() or [{"type": "alive"}]:
                await socket.send_json(message)
