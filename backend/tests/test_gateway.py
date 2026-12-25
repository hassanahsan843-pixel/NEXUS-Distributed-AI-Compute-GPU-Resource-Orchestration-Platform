import asyncio
import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from conftest import AppFactory, connect
from fastapi import HTTPException
from pydantic import BaseModel

from nexus.gateway.tracing import trace_id_from
from nexus.platform.errors import FieldError, NexusError

TRACE = "4bf92f3577b34da6a3ce929d0e0e4736"
CONTRACT = Path(__file__).parents[2] / "docs/api/openapi.yaml"


def check_problem(response: httpx.Response, status: int, code: str) -> dict[str, Any]:
    body: dict[str, Any] = response.json()
    assert (response.status_code, body["status"], body["code"]) == (status, status, code)
    assert response.headers["content-type"] == "application/problem+json"
    assert body["trace_id"] == response.headers["X-Trace-Id"] != ""
    assert body["type"].endswith("/" + code)
    return body


async def test_health(client: httpx.AsyncClient) -> None:
    assert (await client.get("/healthz")).json() == {"status": "ok", "checks": {"loop": True}}
    assert (await client.get("/readyz")).json() == {"status": "ok", "checks": {"database": True}}


async def test_lost_database_makes_the_process_unready_but_not_dead(make_app: AppFactory) -> None:
    async def broken() -> None:
        raise OSError("db.internal refused")

    async def hanging() -> None:
        await asyncio.sleep(30)

    async with connect(make_app({"a": broken, "b": hanging})) as c:
        response = await c.get("/readyz")
        body = check_problem(response, 503, "NOT_READY")
        assert [e["field"] for e in body["errors"]] == ["a", "b"]
        assert "db.internal" not in response.text
        assert (await c.get("/healthz")).status_code == 200


async def test_stuck_loop_makes_the_process_dead(make_app: AppFactory) -> None:
    async with connect(make_app(alive=lambda: False)) as c:
        check_problem(await c.get("/healthz"), 503, "NOT_READY")


async def test_every_error_is_a_problem(make_app: AppFactory) -> None:
    class Body(BaseModel):
        password: int

    app = make_app()

    @app.post("/body")
    async def body(_: Body) -> None: ...

    @app.get("/quota")
    async def quota() -> None:
        class ExceedsQuota(NexusError):
            status, code, title = 422, "EXCEEDS_QUOTA", "Too large"

        raise ExceedsQuota("Limit is 4", errors=[FieldError("resources.gpu", "EXCEEDS_QUOTA", "At most 4")])

    @app.get("/crash")
    async def crash() -> None:
        raise RuntimeError("table nexus.users")

    @app.get("/login")
    async def login() -> None:
        raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})

    async with connect(app) as c:
        check_problem(await c.get("/missing"), 404, "NOT_FOUND")
        check_problem(await c.delete("/healthz"), 405, "METHOD_NOT_ALLOWED")
        check_problem(
            await c.post("/body", content="{", headers={"Content-Type": "application/json"}),
            400,
            "MALFORMED_REQUEST",
        )
        invalid = await c.post("/body", json={"password": "hunter22"})
        assert check_problem(invalid, 422, "VALIDATION_FAILED")["errors"][0]["field"] == "password"
        assert "hunter22" not in invalid.text
        assert check_problem(await c.get("/quota"), 422, "EXCEEDS_QUOTA")["detail"] == "Limit is 4"
        assert "nexus.users" not in str(check_problem(await c.get("/crash"), 500, "INTERNAL_ERROR"))
        assert (await c.get("/login")).headers["WWW-Authenticate"] == "Bearer"


async def test_trace_id_is_accepted_and_logged(
    client: httpx.AsyncClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        response = await client.get(
            "/x?token=hunter22", headers={"traceparent": f"00-{TRACE}-00f067aa0ba902b7-01"}
        )
    assert response.headers["X-Trace-Id"] == TRACE
    record = next(r for r in caplog.records if r.name == "nexus.request")
    assert (record.__dict__["path"], record.__dict__["status"]) == ("/x", 404)
    assert "hunter22" not in json.dumps(record.__dict__, default=str)


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "x",
        f"ff-{TRACE}-00f067aa0ba902b7-01",
        f"00-{'0' * 32}-00f067aa0ba902b7-01",
        f"00-{TRACE}-{'0' * 16}-01",
    ],
)
def test_invalid_trace_header_gives_a_new_id(header: str | None) -> None:
    first, second = trace_id_from(header), trace_id_from(header)
    assert len(first) == 32
    assert TRACE != first != second


def test_generated_api_agrees_with_the_contract(make_app: AppFactory) -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))["paths"]
    for path, methods in make_app().openapi()["paths"].items():
        for method, operation in methods.items():
            agreed = contract[path][method]
            assert operation["operationId"] == agreed["operationId"]
            assert operation["tags"] == agreed["tags"]
            assert operation["responses"].keys() == agreed["responses"].keys()
