"""One JSON object per line. Tenant, job, attempt and trace IDs come from the context (FR-OBS-05)."""

import json
import logging
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, Literal

ContextField = Literal["org_id", "job_id", "attempt_id", "trace_id"]
CONTEXT_FIELDS: tuple[ContextField, ...] = ("org_id", "job_id", "attempt_id", "trace_id")
_context: ContextVar[dict[str, str] | None] = ContextVar("nexus_log_context", default=None)

_STANDARD = set(logging.makeLogRecord({}).__dict__) | {"message", "asctime", "color_message"}
_SECRET_NAME = re.compile(r"passw|secret|token|authorization|cookie|api_?key|private_?key|credential", re.I)
_URL_PASSWORD = re.compile(r"(://[^:/@\s]*:)[^@/\s]+@")


@contextmanager
def log_context(**ids: str | None) -> Iterator[None]:
    """Adds IDs to every log line inside the block, also in tasks started there."""
    unknown = set(ids) - set(CONTEXT_FIELDS)
    if unknown:
        raise TypeError(f"unknown log context: {sorted(unknown)}")
    reset = _context.set((_context.get() or {}) | {k: v for k, v in ids.items() if v is not None})
    try:
        yield
    finally:
        _context.reset(reset)


def current(field: ContextField) -> str | None:
    return (_context.get() or {}).get(field)


def redact(value: Any) -> Any:
    """Hides values whose name says that they are secret, and passwords in addresses."""
    if isinstance(value, str):
        return _URL_PASSWORD.sub(r"\1[REDACTED]@", value)
    if isinstance(value, dict):
        return {str(k): "[REDACTED]" if _SECRET_NAME.search(str(k)) else redact(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [redact(v) for v in value]
    return value if value is None or isinstance(value, bool | int | float) else redact(str(value))


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self._service = service

    def format(self, record: logging.LogRecord) -> str:
        extra = {k: v for k, v in record.__dict__.items() if k not in _STANDARD}
        line: dict[str, Any] = redact(extra)
        if record.exc_info:
            line["exception"] = redact(self.formatException(record.exc_info))
        # Written last, so that an extra field cannot replace them.
        line |= {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self._service,
            "logger": record.name,
            "message": redact(record.getMessage()),
        }
        line |= {field: current(field) for field in CONTEXT_FIELDS}
        return json.dumps(line, ensure_ascii=False)


def _without_websockets(record: logging.LogRecord) -> bool:
    return "WebSocket" not in str(record.msg)


def configure_logging(service: str, level: str) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    logging.basicConfig(level=level, handlers=[handler], force=True)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers, logger.propagate = [], True
    # uvicorn logs the address of each WebSocket with its ticket. The gateway writes its own line.
    logging.getLogger("uvicorn.error").addFilter(_without_websockets)
    logging.getLogger("uvicorn.access").disabled = True  # the gateway writes its own line per request
