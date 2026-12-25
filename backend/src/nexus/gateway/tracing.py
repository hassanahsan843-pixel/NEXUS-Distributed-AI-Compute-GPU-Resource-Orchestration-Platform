"""Outermost middleware: trace ID, one log line per request, and the last safety net for errors."""

import logging
import re
import secrets
import time

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexus.gateway.problems import internal_problem
from nexus.platform.logging import log_context

log = logging.getLogger("nexus.request")
_TRACEPARENT = re.compile(r"(?!ff)[0-9a-f]{2}-(?!0{32})([0-9a-f]{32})-(?!0{16})[0-9a-f]{16}-[0-9a-f]{2}")
_QUIET = {"/healthz", "/readyz"}


def trace_id_from(traceparent: str | None) -> str:
    """The caller's trace ID if the header is valid, otherwise a new one."""
    match = _TRACEPARENT.fullmatch(traceparent or "")
    return match[1] if match else secrets.token_hex(16)


class TraceMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        trace_id = trace_id_from(Headers(scope=scope).get("traceparent"))
        started, status = time.perf_counter(), 0

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Trace-Id"] = trace_id
            await send(message)

        with log_context(trace_id=trace_id):
            try:
                await self._app(scope, receive, send_with_id)
            except Exception:
                log.exception("unhandled error")
                if status:  # the response has begun, so it can only be cut off
                    raise
                await internal_problem()(scope, receive, send_with_id)
            finally:
                route = getattr(scope.get("route"), "path", None)
                level = logging.DEBUG if scope["path"] in _QUIET and status < 400 else logging.INFO
                principal = scope.get("state", {}).get("principal")
                org = principal.org_id if principal else None
                # The query string is left out, because it can hold tokens.
                with log_context(org_id=str(org) if org else None):
                    log.log(
                        level,
                        "request",
                        extra={
                            "method": scope["method"],
                            "path": scope["path"],
                            "route": route,
                            "status": status,
                            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
                        },
                    )
