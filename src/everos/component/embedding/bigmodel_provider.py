"""BigModel embedding provider."""

from __future__ import annotations

import asyncio
import inspect
import json
from collections.abc import Sequence
from typing import Any

import openai

from everos.component.bigmodel_auth import build_bigmodel_headers
from everos.component.config.service_config import ServiceConfig
from everos.component.request_context import get_current_request_id
from everos.core.observability.tracing import gen_request_id

from .protocol import EmbeddingError

DEFAULT_BIGMODEL_EMBEDDING_BASE_URL = (
    "http://eagw-gateway-sf.paic.com.cn:80/pingan/bigModel/api/v1"
)
_BIGMODEL_SECTION = "bigmodel"


class BigModelEmbeddingProvider:
    """BigModel embedding provider with concurrency control.

    The BigModel embedding docs show ``input`` as a single string, so
    ``embed_batch`` sends one request per text and preserves input order.
    """

    def __init__(
        self,
        *,
        model: str,
        base_url: str | None = None,
        api_key: str = "",
        app_key: str | None = None,
        app_secret: str | None = None,
        rsa_private_key: str | None = None,
        scene_id: str | None = None,
        request_id: str | None = None,
        embedding_format: str = "float",
        dim: int = 1024,
        timeout: float = 30.0,
        max_retries: int = 3,
        max_concurrent: int = 5,
    ) -> None:
        config = ServiceConfig()
        self.dim = dim
        self._model = model
        self._app_key = _configured(
            config,
            "embedding_app_key",
            app_key,
            required="BigModel embedding app_key",
        )
        self._app_secret = _configured(
            config,
            "embedding_app_secret",
            app_secret,
            required="BigModel embedding app_secret",
        )
        self._rsa_private_key = _configured(
            config,
            "rsa_private_key",
            rsa_private_key,
            required="BigModel embedding rsa_private_key",
        )
        self._scene_id = _configured(
            config,
            "embedding_scene_id",
            scene_id,
            required="BigModel embedding scene_id",
        )
        self._request_id = request_id
        self._embedding_format = _configured(
            config,
            "embedding_format",
            embedding_format,
            fallback="float",
        )
        self._semaphore = asyncio.Semaphore(max_concurrent)
        configured_base_url = _configured(
            config,
            "embedding_base_url",
            base_url,
            fallback=DEFAULT_BIGMODEL_EMBEDDING_BASE_URL,
        )

        client_kwargs: dict[str, Any] = {
            "api_key": api_key or "bigmodel-header-auth",
            "base_url": configured_base_url.rstrip("/"),
            "timeout": timeout,
            "max_retries": max_retries,
        }

        self._client = openai.AsyncOpenAI(**client_kwargs)

    async def embed(self, text: str) -> list[float]:
        """Embed a single string."""
        async with self._semaphore:
            raw_response: Any | None = None
            try:
                raw_response = await self._client.embeddings.with_raw_response.create(
                    model=self._model,
                    input=text,
                    extra_body=self._build_extra_body(),
                    extra_headers=build_bigmodel_headers(
                        open_api_code="API036019",
                        open_api_credential="CR00000052",
                        app_key=self._app_key,
                        app_secret=self._app_secret,
                        rsa_private_key=self._rsa_private_key,
                    ),
                )
                business_error = _format_bigmodel_business_error(raw_response)
                if business_error is not None:
                    raise EmbeddingError(business_error)
                response = raw_response.parse()
                if inspect.isawaitable(response):
                    response = await response
            except openai.APIStatusError as exc:
                raise EmbeddingError(_format_api_status_error(exc)) from exc
            except (openai.OpenAIError, ValueError) as exc:
                raise EmbeddingError(
                    _format_embedding_error(exc, raw_response)
                ) from exc
        return list(response.data[0].embedding[: self.dim])

    async def embed_batch(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed many strings, preserving input order."""
        if not texts:
            return []
        return await asyncio.gather(*(self.embed(text) for text in texts))

    def _build_extra_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "scene_id": self._scene_id,
            "encoding_format": self._embedding_format,
        }
        body["request_id"] = (
            get_current_request_id() or self._request_id or gen_request_id()
        )
        return body


def _configured(
    config: ServiceConfig,
    option: str,
    override: str | None = None,
    *,
    fallback: str | None = None,
    required: str | None = None,
) -> str:
    value = config.get(_BIGMODEL_SECTION, option, fallback=None)
    value = value or override or fallback
    if required and not value:
        raise ValueError(
            f"{required} is not configured in " "component/config/config_<ENV>.conf"
        )
    return value or ""


def _format_api_status_error(exc: openai.APIStatusError) -> str:
    return (
        f"{exc}; BigModel raw response "
        f"status={exc.status_code} body={_truncate(exc.response.text)}"
    )


def _format_embedding_error(exc: Exception, raw_response: Any | None) -> str:
    if raw_response is None:
        return str(exc)
    return (
        f"{exc}; BigModel raw response "
        f"status={getattr(raw_response, 'status_code', 'unknown')} "
        f"body={_truncate(str(getattr(raw_response, 'text', '')))}"
    )


def _format_bigmodel_business_error(raw_response: Any) -> str | None:
    text = str(getattr(raw_response, "text", ""))
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None

    success = payload.get("success")
    result_code = payload.get("resultCode")
    if success is not False and _is_success_result_code(result_code):
        return None

    result_msg = (
        payload.get("resultMsg") or payload.get("message") or payload.get("msg")
    )
    return (
        "BigModel embedding request failed"
        f" status={getattr(raw_response, 'status_code', 'unknown')}"
        f" resultCode={result_code}"
        f" resultMsg={result_msg}"
        f" body={_truncate(text)}"
    )


def _truncate(value: str, limit: int = 4000) -> str:
    if len(value) <= limit:
        return value
    return f"{value[:limit]}...<truncated {len(value) - limit} chars>"


def _is_success_result_code(value: Any) -> bool:
    if value is None:
        return True
    return str(value).strip() in {"0", "000000", "200"}
