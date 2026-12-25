"""FR-RES-05: when a silent node changes its state, and when too many are silent at once."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from nexus.resource.domain import NodeState, Watched, judge_silence

NOW = datetime(2026, 1, 1, tzinfo=UTC)
LONG_AGO = NOW - timedelta(days=1)


def node(number: int, silent: float, state: NodeState = "READY") -> Watched:
    return Watched(UUID(int=number), state, NOW - timedelta(seconds=silent))


def judge(*nodes: Watched, since: datetime = LONG_AGO) -> tuple[dict[int, str], int]:
    changes, held = judge_silence(nodes, NOW, since, timedelta(seconds=15), timedelta(seconds=45))
    return {n.id.int: state for n, state in changes}, len(held)


@pytest.mark.parametrize(
    ("state", "silent", "after"),
    [
        ("READY", 14.9, None),
        ("READY", 15, "SUSPECT"),
        ("READY", 500, "SUSPECT"),  # never two steps at once
        ("SUSPECT", 44.9, None),
        ("SUSPECT", 45, "LOST"),
        ("DRAINING", 44.9, None),
        ("DRAINING", 45, "LOST"),
        ("READY", -5, None),
    ],
)
def test_limits(state: NodeState, silent: float, after: str | None) -> None:
    assert judge(node(1, silent, state)) == ({1: after} if after else {}, 0)


def test_silence_before_an_interruption_proves_nothing() -> None:
    silent = node(1, 500), node(2, 500, "SUSPECT")
    assert judge(*silent, since=NOW - timedelta(seconds=14)) == ({}, 0)
    assert judge(*silent, since=NOW - timedelta(seconds=15)) == ({1: "SUSPECT"}, 0)
    assert judge(*silent, since=NOW - timedelta(seconds=45)) == ({1: "SUSPECT", 2: "LOST"}, 0)


def fleet(silent: int, of: int, apart: float = 0) -> list[Watched]:
    gone = [node(i, 100 + i * apart, "SUSPECT") for i in range(silent)]
    return gone + [node(i, 1) for i in range(silent, of)]


def test_more_than_half_at_once_are_not_lost() -> None:
    assert judge(*fleet(11, 20)) == ({}, 11)
    changes, held = judge(*fleet(10, 20))  # half is not more than half
    assert (len(changes), set(changes.values()), held) == (10, {"LOST"}, 0)


def test_the_loss_must_be_within_a_minute() -> None:
    assert judge(*fleet(4, 6, apart=20)) == ({}, 4)  # 60 s from the first to the last
    changes, held = judge(*fleet(4, 6, apart=20.1))
    assert (len(changes), held) == (4, 0)


def test_one_or_two_nodes_are_no_mass() -> None:
    assert judge(*fleet(2, 2)) == ({0: "LOST", 1: "LOST"}, 0)
    assert judge(*fleet(3, 3)) == ({}, 3)


def test_suspect_is_not_held_back() -> None:
    assert judge(*(node(i, 20) for i in range(5))) == (dict.fromkeys(range(5), "SUSPECT"), 5)
