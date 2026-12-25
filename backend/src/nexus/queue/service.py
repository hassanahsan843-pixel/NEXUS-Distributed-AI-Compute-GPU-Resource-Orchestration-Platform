"""Use cases of queues. The only part of this module that others may import."""

from dataclasses import dataclass
from typing import get_args
from uuid import UUID

from nexus.platform.http import Page, Principal
from nexus.platform.uow import Transaction, UnitOfWork
from nexus.queue import repository, schemas
from nexus.queue.schemas import Priority

__all__ = ["Priority", "Queue", "Queues", "find_queue", "over_ceiling"]
_RANK: dict[Priority, int] = {name: rank for rank, name in enumerate(get_args(Priority))}


@dataclass(frozen=True, slots=True)
class Queue:
    id: UUID
    name: str
    max_priority: Priority


async def find_queue(tx: Transaction, org: UUID, team: UUID, name: str) -> Queue | None:
    """A queue that this team may use. One of another team is as unknown as one that does not exist."""
    row = await repository.find(tx, org, team, name)
    return Queue(row.id, row.name, row.max_priority) if row else None


def over_ceiling(queue: Queue, priority: Priority) -> bool:
    return _RANK[priority] > _RANK[queue.max_priority]


class Queues:
    def __init__(self, api: UnitOfWork) -> None:
        self._api = api

    async def list(self, caller: Principal, page: Page) -> tuple[list[schemas.Queue], UUID | None]:
        async with self._api(caller.actor()) as tx:
            rows = await repository.queues(tx, caller.organization, page.limit + 1, page.after)
        shown = [schemas.Queue.model_validate(r, from_attributes=True) for r in rows[: page.limit]]
        return shown, shown[-1].id if len(rows) > page.limit else None
