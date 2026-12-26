import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import yaml
from conftest import AppFactory, connect
from fastapi import HTTPException
from pydantic import BaseModel

from nexus.gateway.api import PREFIX, PUBLIC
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


def shape(schema: Any, document: dict[str, Any]) -> Any:
    """What a client sees of a schema: fields, which are required, formats, limits and allowed values."""
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[1]
        return shape(document["components"]["schemas"][name], document)
    options = [s for s in schema.get("anyOf", []) if s != {"type": "null"}]
    if options:
        return shape(options[0], document)
    kind = schema.get("type")
    if isinstance(kind, list):  # ["string", "null"]
        kind = kind[0]
    if kind == "object":
        fields = {name: shape(s, document) for name, s in schema.get("properties", {}).items()}
        return (fields, set(schema.get("required", [])), schema.get("additionalProperties", True))
    if kind == "array":
        return [shape(schema["items"], document)]
    enum = schema.get("enum") or ([schema["const"]] if "const" in schema else [])
    limits = {k: schema.get(k) for k in ("minLength", "maxLength", "minimum", "maximum")}
    if kind != "string":
        return (kind, limits)
    return (kind, schema.get("format"), set(enum), limits)


def bodies(operation: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    found = {"request": operation.get("requestBody", {})} | operation["responses"]
    schemas = {k: v.get("content", {}).get("application/json", {}).get("schema") for k, v in found.items()}
    return {k: shape(v, document) for k, v in schemas.items() if v and (k == "request" or k[0] == "2")}


def test_generated_api_agrees_with_the_contract(make_app: AppFactory) -> None:
    contract = yaml.safe_load(CONTRACT.read_text(encoding="utf-8"))
    document = make_app().openapi()
    assert len(document["paths"]) > 2
    for path, methods in document["paths"].items():
        for method, operation in methods.items():
            agreed = contract["paths"][path.removeprefix(PREFIX)][method]
            for part in ("operationId", "tags", "summary"):
                assert operation[part] == agreed[part], path
            if path.startswith(PREFIX):  # the health endpoints have no login
                assert operation["x-permission"] == agreed["x-permission"], path
            assert operation["responses"].keys() == agreed["responses"].keys(), path
            assert bodies(operation, document) == bodies(agreed, contract), path
            if path.startswith(PREFIX):  # the health endpoints lie outside and are always open
                public = agreed["x-permission"] == "public"
                assert (operation["operationId"] in PUBLIC) == public, path


WRONG: tuple[dict[str, str], ...] = (
    {},
    {"Authorization": "Bearer x.y.z"},
    {"Authorization": "Basic YTpi"},
    {"X-API-Key": "nxk_x"},
)
JOB = {
    "name": "x",
    "type": "BATCH",
    "resources": {"cpu": 1, "memory": "1Gi"},
    "execution": {"image": "x:1", "command": ["x"]},
}
BODIES: dict[str, dict[str, Any]] = {
    "changePassword": {"current_password": "x", "new_password": "x" * 12},
    "createOrganization": {"name": "New one", "slug": "new-one"},
    "updateOrganization": {"name": "Renamed"},
    "createTeam": {"name": "New one"},
    "updateTeam": {"name": "Renamed"},
    "updateMember": {"role": "VIEWER"},
    "createInvitation": {"email": "new@example.test", "role": "VIEWER"},
    "acceptInvitation": {"token": "x"},
    "createNodePool": {"name": "New one", "provider": "MANUAL"},
    "createApiKey": {"name": "script", "scopes": ["org:read"]},
    "submitJob": JOB,
    "validateJob": JOB,
}
KEY = {"Idempotency-Key": "a-test-key"}


async def test_large_bodies_are_refused(make_app: AppFactory) -> None:
    async def parts(size: int) -> AsyncIterator[bytes]:  # sent without Content-Length
        yield b'{"email": "'
        for _ in range(size // 1000):
            yield b"x" * 1000

    async with connect(make_app()) as c:
        login, headers = f"{PREFIX}/auth/login", {"Content-Type": "application/json"}
        check_problem(await c.post(login, content=b"x" * 1_100_000, headers=headers), 413, "BODY_TOO_LARGE")
        check_problem(await c.post(login, content=parts(1_100_000), headers=headers), 413, "BODY_TOO_LARGE")
        check_problem(await c.post(login, content=parts(900_000), headers=headers), 400, "MALFORMED_REQUEST")


async def test_every_endpoint_needs_a_login_unless_it_is_public(make_app: AppFactory) -> None:
    app = make_app()
    checked = 0
    async with connect(app) as c:
        for path, methods in app.openapi()["paths"].items():
            for method, operation in methods.items():
                if path.startswith(PREFIX) and operation["operationId"] not in PUBLIC:
                    for headers in WRONG:
                        address = re.sub(r"\{\w+\}", str(uuid4()), path)
                        body = BODIES.get(operation["operationId"])  # valid, or the answer could be about it
                        response = await c.request(method, address, headers=headers | KEY, json=body)
                        check_problem(response, 401, "NOT_AUTHENTICATED")
                        assert response.headers["WWW-Authenticate"] == "Bearer"
                        checked += 1
    assert checked == 4 * 37
