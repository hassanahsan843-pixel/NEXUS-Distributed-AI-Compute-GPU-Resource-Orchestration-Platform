"""Every error leaves the API as application/problem+json (RFC 9457)."""

import logging
from collections.abc import Sequence
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from nexus.platform.errors import FieldError, NexusError, NotFound
from nexus.platform.http import FieldProblem, Problem
from nexus.platform.logging import current

log = logging.getLogger(__name__)
_HTTP_CODES = {
    400: "MALFORMED_REQUEST",
    401: "NOT_AUTHENTICATED",
    403: "NOT_PERMITTED",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    413: "BODY_TOO_LARGE",
    429: "RATE_LIMITED",
}


def problem(
    status: int, code: str, title: str, detail: str | None = None, errors: Sequence[FieldError] = ()
) -> JSONResponse:
    body = Problem(
        type=f"https://nexus.example/errors/{code}",
        title=title,
        status=status,
        code=code,
        detail=detail,
        trace_id=current("trace_id") or "",
        errors=[FieldProblem(field=e.field, code=e.code, message=e.message) for e in errors] or None,
    )
    return JSONResponse(body.model_dump(exclude_none=True), status, media_type="application/problem+json")


def internal_problem() -> JSONResponse:
    return problem(NexusError.status, NexusError.code, NexusError.title)


async def _nexus(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, NexusError)  # noqa: S101
    response = problem(error.status, error.code, error.title, error.detail, error.errors)
    response.headers.update(error.headers)
    return response


async def _http(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101
    code = _HTTP_CODES.get(
        error.status_code, "INTERNAL_ERROR" if error.status_code >= 500 else "MALFORMED_REQUEST"
    )
    response = problem(error.status_code, code, HTTPStatus(error.status_code).phrase)
    response.headers.update(error.headers or {})
    return response


async def _validation(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)  # noqa: S101
    found: Sequence[Any] = error.errors()
    if any(e["type"] == "json_invalid" for e in found):
        return problem(400, "MALFORMED_REQUEST", "The body is not valid JSON")
    places = {e["loc"][0] for e in found}
    if "path" in places:  # no object has an ID of this form
        return problem(404, NotFound.code, NotFound.title)
    # The rejected value is not repeated: it can be a password.
    fields = [
        FieldError(".".join(str(p) for p in e["loc"][1:]) or str(e["loc"][0]), "VALIDATION_FAILED", e["msg"])
        for e in found
    ]
    if "query" in places:
        return problem(400, "MALFORMED_REQUEST", "The query is not valid", errors=fields)
    return problem(422, "VALIDATION_FAILED", "Some values are not valid", errors=fields)


def install(app: FastAPI) -> None:
    app.add_exception_handler(NexusError, _nexus)
    app.add_exception_handler(HTTPException, _http)
    app.add_exception_handler(RequestValidationError, _validation)
