"""Kunpeng embedding provider using direct async HTTP calls."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import httpx

from everos.component.config.service_config import ServiceConfig
from everos.component.kunpeng_auth import KunpengAuthClient, KunpengAuthError
from everos.component.request_context import get_current_request_id
from everos.core.observability.tracing import gen_request_id

from .protocol import EmbeddingError

_KUNPENG_SECTION = "kunpeng"


class KunpengEmbeddingProvider:
    """Kunpeng embedding provider with bounded async concurrency."""

    def __init__(
        self,
        *,
        service_id: str | None = None,
        private_key: str | None = None,
        agent_type: str | None = None,
        user_id: str,
        model: str | None = None,
        dim: int = 1024,
        timeout: float = 30.0,
        max_concurrent: int = 5,
        env: str | None = None,
    ) -> None:
        config = ServiceConfig(env)
        self.dim = dim
        self._embedding_url = config.get("kunpeng", "embedding_url")
        self._service_id = _configured(
            config,
            "embedding_service_id",
            service_id,
            required="Kunpeng embedding service_id",
        )
        private_key = _configured(
            config,
            "embedding_private_key",
            private_key,
            required="Kunpeng embedding private_key",
        )
        self._agent_type = _configured(
            config,
            "embedding_agent_type",
            agent_type,
            required="Kunpeng embedding agent_type",
        )
        self._user_id = user_id
        self._model = model
        self._timeout = timeout
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._auth = KunpengAuthClient(
            token_url=config.get("kunpeng", "token_url"),
            service_id=self._service_id,
            private_key=private_key,
            timeout=timeout,
        )

    async def embed(self, text: str) -> list[float]:
        vectors = await self._embed_sentences([text])
        if not vectors:
            raise EmbeddingError("Kunpeng embedding response contains no vectors")
        return vectors[0]

    async def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        return await self._embed_sentences(list(texts))

    async def _embed_sentences(self, sentences: list[str]) -> list[list[float]]:
        token = await self._access_token()
        request_id = get_current_request_id() or gen_request_id()
        payload: dict[str, Any] = {
            "serviceId": self._service_id,
            "agentType": self._agent_type,
            "userId": self._user_id,
            "sentences": sentences,
            "accessToken": token,
        }
        if self._model:
            payload["model"] = self._model
        payload["requestId"] = request_id
        payload["request_id"] = request_id

        async with self._semaphore:
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    response = await client.post(
                        self._embedding_url,
                        json=payload,
                        headers={
                            "Content-Type": "application/json",
                            "accessToken": token,
                        },
                    )
                    response.raise_for_status()
                    data = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                raise EmbeddingError(str(exc)) from exc
        return [vector[: self.dim] for vector in _extract_vectors(data)]

    async def _access_token(self) -> str:
        try:
            return await self._auth.get_access_token()
        except KunpengAuthError as exc:
            raise EmbeddingError(str(exc)) from exc


def _extract_vectors(data: Any) -> list[list[float]]:
    value = _lookup(data, "data", "vectors")
    if value is None:
        value = _lookup(data, "vectors")
    if value is None:
        value = _lookup(data, "result", "vectors")
    if not isinstance(value, list) or any(not isinstance(item, list) for item in value):
        raise EmbeddingError("Kunpeng embedding response does not contain vectors")
    return [[float(item) for item in vector] for vector in value]


def _lookup(data: Any, *path: object) -> Any:
    current = data
    for item in path:
        if isinstance(item, int):
            if not isinstance(current, list) or len(current) <= item:
                return None
            current = current[item]
        else:
            if not isinstance(current, dict):
                return None
            current = current.get(item)
    return current


def _configured(
    config: ServiceConfig,
    option: str,
    override: str | None = None,
    *,
    required: str,
) -> str:
    value = config.get(_KUNPENG_SECTION, option, fallback=None)
    value = value or override
    if not value:
        raise ValueError(
            f"{required} is not configured in component/config/config_<ENV>.conf"
        )
    return value
