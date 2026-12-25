"""What the server of the agents does when the agent disappears during an answer."""

import logging
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

import pytest

from nexus.gateway.agents import _stream
from nexus.platform import worker_pb2 as pb


class Call:
    """gRPC frees the call when the agent is gone. The real one then crashes the process."""

    freed = False

    def peer(self) -> str:
        assert not self.freed, "the call no longer exists"
        return "ipv4:10.0.0.7:5000"


async def nothing() -> AsyncIterator[Any]:
    return
    yield


async def test_an_agent_that_disappears_during_an_answer(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)
    closed = []

    async def work(_: AsyncIterator[Any], __: Any) -> AsyncGenerator[Any]:
        try:
            while True:
                yield pb.ControlMessage()
        finally:
            closed.append(True)

    call = Call()
    answers = _stream(work, pb.AgentMessage, pb.ControlMessage).stream_stream(nothing(), call)
    await anext(answers)
    call.freed = True
    await answers.aclose()
    assert closed == [True]
    [record] = [r for r in caplog.records if r.message == "agent request"]
    assert vars(record)["address"] == "10.0.0.7"
