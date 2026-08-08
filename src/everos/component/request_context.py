"""Request-scoped context shared by provider adapters."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_request_id_var: ContextVar[str | None] = ContextVar(
    "everos_request_id",
    default=None,
)
_session_id_var: ContextVar[str | None] = ContextVar(
    "everos_session_id",
    default=None,
)
_owner_id_var: ContextVar[str | None] = ContextVar(
    "everos_owner_id",
    default=None,
)


def get_current_request_id() -> str | None:
    return _request_id_var.get()


def get_current_session_id() -> str | None:
    return _session_id_var.get()


def get_current_owner_id() -> str | None:
    return _owner_id_var.get()


@contextmanager
def request_context(
    request_id: str,
    *,
    session_id: str | None = None,
    owner_id: str | None = None,
) -> Iterator[None]:
    request_token = _request_id_var.set(request_id)
    session_token = _session_id_var.set(session_id)
    owner_token = _owner_id_var.set(owner_id)
    try:
        yield
    finally:
        _owner_id_var.reset(owner_token)
        _session_id_var.reset(session_token)
        _request_id_var.reset(request_token)
