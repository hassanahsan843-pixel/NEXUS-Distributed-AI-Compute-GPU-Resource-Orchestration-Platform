"""TC-UNI-06, log format part."""

import asyncio
import json
import logging
import sys
from typing import Any

import pytest

from nexus.platform.logging import JsonFormatter, current, log_context

REQUIRED = {"time", "level", "service", "logger", "message", "org_id", "job_id", "attempt_id", "trace_id"}


def line(message: str = "hello", *args: object, exc: bool = False, **extra: object) -> dict[str, Any]:
    logger = logging.getLogger("test")
    info = sys.exc_info() if exc else None
    record = logger.makeRecord("test", logging.INFO, "f", 1, message, args, info, extra=extra)
    text = JsonFormatter("api").format(record)
    assert "\n" not in text
    result: dict[str, Any] = json.loads(text)
    return result


def test_required_fields_are_always_present() -> None:
    assert line().keys() == REQUIRED
    with log_context(org_id="o", job_id="j", attempt_id="a", trace_id="t"):
        found = line(gpus=4)
    assert (found["org_id"], found["job_id"], found["attempt_id"], found["trace_id"]) == ("o", "j", "a", "t")
    assert found["gpus"] == 4


def test_context_is_nested_and_restored() -> None:
    with log_context(org_id="o"):
        with log_context(job_id="j"):
            assert (line()["org_id"], line()["job_id"]) == ("o", "j")
        assert line()["job_id"] is None
    assert line()["org_id"] is None


async def test_parallel_tasks_do_not_mix_their_ids() -> None:
    async def job(name: str) -> str | None:
        with log_context(job_id=name):
            await asyncio.sleep(0.001)
            return current("job_id")

    names = [str(i) for i in range(50)]
    assert await asyncio.gather(*map(job, names)) == names


def test_unknown_context_is_a_mistake() -> None:
    with pytest.raises(TypeError), log_context(user="x"):
        pass


def test_secrets_are_removed() -> None:
    found = json.dumps(
        [
            line("connect to postgresql://nexus:hunter22@db/x"),
            line("%s", "redis://:hunter22@r"),
            line(api_key="hunter22", headers={"Authorization": "hunter22", "a": ["u://x:hunter22@h"]}),
        ]
    )
    assert "hunter22" not in found
    assert found.count("[REDACTED]") == 5
    try:
        raise ValueError("postgresql://nexus:hunter22@db/x")
    except ValueError:
        found = json.dumps(line(exc=True))
    assert "hunter22" not in found
    assert "ValueError" in found


def test_a_message_cannot_forge_a_line_or_a_field() -> None:
    assert line('x"}\n{"level":"ERROR"}')["level"] == "INFO"
    assert line(service="evil", org_id="evil", level="evil") | {"time": ""} == line() | {"time": ""}
