"""Request-scoped context shared by provider adapters."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_request_id_var: ContextVar[str | None] = ContextVar(
    "everos_request_id",
    default=None,
)


def get_current_request_id() -> str | None:
    return _request_id_var.get()


@contextmanager
def request_context(request_id: str) -> Iterator[None]:
    token = _request_id_var.set(request_id)
    try:
        yield
    finally:
        _request_id_var.reset(token)
