"""Timing wrappers for external model calls."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from everos.component.request_context import (
    get_current_owner_id,
    get_current_request_id,
    get_current_session_id,
)
from everos.core.observability.logging import get_logger
from everos.core.observability.timing import elapsed_ms, timing_start

logger = get_logger(__name__)


def _text_chars(texts: Sequence[str]) -> int:
    return sum(len(text) for text in texts)


def _usage_fields(response: Any) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    fields: dict[str, int] = {}
    for attr in ("prompt_tokens", "completion_tokens", "total_tokens"):
        value = getattr(usage, attr, None)
        if value is not None:
            fields[attr] = int(value)
    return fields


class TimedLLMClient:
    """Wrap an LLM client and log elapsed time for every chat call."""

    def __init__(self, inner: Any, *, provider: str, model: str | None) -> None:
        self.__wrapped__ = inner
        self._inner = inner
        self._provider = provider
        self._model = model

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def chat(self, *args: Any, **kwargs: Any) -> Any:
        messages = kwargs.get("messages")
        if messages is None and args:
            messages = args[0]
        message_count = len(messages) if hasattr(messages, "__len__") else None
        start = timing_start()
        try:
            response = await self._inner.chat(*args, **kwargs)
        except Exception as exc:
            logger.info(
                "【模型耗时-LLM】",
                request_id=get_current_request_id(),
                session_id=get_current_session_id(),
                owner_id=get_current_owner_id(),
                provider=self._provider,
                model=self._model,
                duration_ms=elapsed_ms(start),
                success=False,
                message_count=message_count,
                error_type=type(exc).__name__,
            )
            raise
        logger.info(
            "【模型耗时-LLM】",
            request_id=get_current_request_id(),
            session_id=get_current_session_id(),
            owner_id=get_current_owner_id(),
            provider=self._provider,
            model=self._model,
            duration_ms=elapsed_ms(start),
            success=True,
            message_count=message_count,
            **_usage_fields(response),
        )
        return response


class TimedEmbeddingProvider:
    """Wrap an embedding provider and log elapsed time for vector calls."""

    def __init__(self, inner: Any, *, provider: str, model: str | None) -> None:
        self.__wrapped__ = inner
        self._inner = inner
        self._provider = provider
        self._model = model

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @property
    def dim(self) -> int:
        return self._inner.dim

    async def embed(self, text: str) -> list[float]:
        start = timing_start()
        try:
            vector = await self._inner.embed(text)
        except Exception as exc:
            logger.info(
                "【模型耗时-Embedding】",
                request_id=get_current_request_id(),
                session_id=get_current_session_id(),
                owner_id=get_current_owner_id(),
                provider=self._provider,
                model=self._model,
                duration_ms=elapsed_ms(start),
                success=False,
                input_count=1,
                input_chars=len(text),
                error_type=type(exc).__name__,
            )
            raise
        logger.info(
            "【模型耗时-Embedding】",
            request_id=get_current_request_id(),
            session_id=get_current_session_id(),
            owner_id=get_current_owner_id(),
            provider=self._provider,
            model=self._model,
            duration_ms=elapsed_ms(start),
            success=True,
            input_count=1,
            input_chars=len(text),
        )
        return vector

    async def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        start = timing_start()
        try:
            vectors = await self._inner.embed_batch(texts)
        except Exception as exc:
            logger.info(
                "【模型耗时-Embedding】",
                request_id=get_current_request_id(),
                session_id=get_current_session_id(),
                owner_id=get_current_owner_id(),
                provider=self._provider,
                model=self._model,
                duration_ms=elapsed_ms(start),
                success=False,
                input_count=len(texts),
                input_chars=_text_chars(texts),
                error_type=type(exc).__name__,
            )
            raise
        logger.info(
            "【模型耗时-Embedding】",
            request_id=get_current_request_id(),
            session_id=get_current_session_id(),
            owner_id=get_current_owner_id(),
            provider=self._provider,
            model=self._model,
            duration_ms=elapsed_ms(start),
            success=True,
            input_count=len(texts),
            input_chars=_text_chars(texts),
        )
        return vectors


class TimedRerankProvider:
    """Wrap a rerank provider and log elapsed time for every rerank call."""

    def __init__(self, inner: Any, *, provider: str, model: str | None) -> None:
        self.__wrapped__ = inner
        self._inner = inner
        self._provider = provider
        self._model = model

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    async def rerank(
        self,
        query: str,
        documents: Sequence[str],
        *,
        instruction: str | None = None,
    ) -> Any:
        start = timing_start()
        document_count = len(documents)
        try:
            results = await self._inner.rerank(
                query,
                documents,
                instruction=instruction,
            )
        except Exception as exc:
            logger.info(
                "【模型耗时-Rerank】",
                request_id=get_current_request_id(),
                session_id=get_current_session_id(),
                owner_id=get_current_owner_id(),
                provider=self._provider,
                model=self._model,
                duration_ms=elapsed_ms(start),
                success=False,
                query_chars=len(query),
                document_count=document_count,
                instruction_present=instruction is not None,
                error_type=type(exc).__name__,
            )
            raise
        logger.info(
            "【模型耗时-Rerank】",
            request_id=get_current_request_id(),
            session_id=get_current_session_id(),
            owner_id=get_current_owner_id(),
            provider=self._provider,
            model=self._model,
            duration_ms=elapsed_ms(start),
            success=True,
            query_chars=len(query),
            document_count=document_count,
            result_count=len(results),
            instruction_present=instruction is not None,
        )
        return results
