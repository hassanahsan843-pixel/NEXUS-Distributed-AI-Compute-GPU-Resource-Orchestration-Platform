"""A process that kills itself at a chosen point. Started by test_relay.py: crash.py <database> <point>"""

import asyncio
import os
import signal
import sys
from typing import Any
from uuid import uuid4

from events_for_tests import TeamRenamed
from sqlalchemy import text

from database.conftest import engine_of
from nexus.platform import relay as module
from nexus.platform.events import Envelope
from nexus.platform.relay import Consumer, Relay
from nexus.platform.uow import Actor, Transaction, UnitOfWork

POINT = sys.argv[2]


def die(here: str) -> None:
    if here == POINT:
        os.kill(os.getpid(), signal.SIGKILL)


async def apply(tx: Transaction, event: Envelope) -> None:
    await tx.connection.execute(text("INSERT INTO public.effects VALUES (:id)"), {"id": event.id})
    die("inside the consumer")


class Dying(Relay):
    async def _consume(self, consumer: Consumer, row: Any) -> None:
        await super()._consume(consumer, row)
        die("handled, not marked")


async def main() -> None:
    engine = engine_of(sys.argv[1], "worker")
    async with UnitOfWork(engine)(Actor("SYSTEM", "test")) as tx:
        await tx.connection.execute(text("INSERT INTO public.changes VALUES (1)"))
        tx.emit(TeamRenamed(name="x"), entity_id=uuid4(), entity_version=1)
        await tx.flush()
        die("before the commit")
    die("after the commit")
    await Dying(engine, [Consumer("test", frozenset({TeamRenamed.type}), apply)]).round()
    print("end", module.__name__)


asyncio.run(main())
