"""BigModel OpenAI-compatible LLM provider for everos."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import openai

from everos.component.bigmodel_auth import build_bigmodel_headers
from everos.component.config.service_config import ServiceConfig
from everos.component.request_context import get_current_request_id

from .protocol import ChatMessage, ChatResponse, LLMError, Usage

_OPENAI_STANDARD_PARAMS: set[str] = {
    "model",
    "temperature",
    "max_tokens",
    "min_tokens",
    "top_p",
    "frequency_penalty",
    "presence_penalty",
    "n",
    "stop",
    "stream",
    "logprobs",
    "top_logprobs",
    "logit_bias",
    "seed",
    "response_format",
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "user",
    "service_tier",
    "stream_options",
    "reasoning_effort",
    "reasoning",
    "modalities",
    "audio",
    "max_completion_tokens",
    "prediction",
    "include",
    "context_management",
    "truncation",
    "store",
    "extra_body",
    "extra_headers",
    "timeout",
    "max_retries",
}

DEFAULT_BIGMODEL_LLM_BASE_URL = (
    "http://eagw-gateway-sf.paic.com.cn:10086/pingan/bigModel/api/v1"
)
_BIGMODEL_SECTION = "bigmodel"


class BigModelProvider:
    """BigModel provider backed by ``openai.AsyncOpenAI``.

    ``base_url`` should be the OpenAI SDK base path. For the production
    URL from the docs, configure the path ending in ``/api/v1``; the SDK
    appends ``/chat/completions``.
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
        stream: bool = False,
        timeout: float = 60.0,
        temperature: float = 0.0,
        max_tokens: int | None = None,
    ) -> None:
        config = ServiceConfig()
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._app_key = _configured(
            config,
            "llm_app_key",
            app_key,
            required="BigModel LLM app_key",
        )
        self._app_secret = _configured(
            config,
            "llm_app_secret",
            app_secret,
            required="BigModel LLM app_secret",
        )
        self._rsa_private_key = _configured(
            config,
            "rsa_private_key",
            rsa_private_key,
            required="BigModel LLM rsa_private_key",
        )
        self._scene_id = _configured(
            config,
            "llm_scene_id",
            scene_id,
            required="BigModel LLM scene_id",
        )
        self._stream = _configured_bool(config, "llm_stream", stream)
        configured_base_url = _configured(
            config,
            "llm_base_url",
            base_url,
            fallback=DEFAULT_BIGMODEL_LLM_BASE_URL,
        )

        client_kwargs: dict[str, Any] = {
            "api_key": api_key or "bigmodel-header-auth",
            "base_url": configured_base_url.rstrip("/"),
            "timeout": timeout,
        }

        self._client = openai.AsyncOpenAI(**client_kwargs)

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: Mapping[str, Any] | None = None,
        **extra: Any,
    ) -> ChatResponse:
        """Send a BigModel chat-completions request."""
        extra_body: dict[str, Any] = {
            "scene_id": self._scene_id,
            "stream": extra.pop("stream", self._stream),
        }

        req_id = extra.pop("request_id", None) or get_current_request_id()
        if req_id:
            extra_body["request_id"] = req_id

        request: dict[str, Any] = {
            "model": model or self._model,
            "messages": [m.model_dump() for m in messages],
            "temperature": (
                temperature if temperature is not None else self._temperature
            ),
            "extra_body": extra_body,
            "extra_headers": build_bigmodel_headers(
                open_api_code="API035059",
                app_key=self._app_key,
                app_secret=self._app_secret,
                rsa_private_key=self._rsa_private_key,
            ),
        }

        effective_max = max_tokens if max_tokens is not None else self._max_tokens
        if effective_max is not None:
            request["max_tokens"] = effective_max
        if response_format is not None:
            request["response_format"] = dict(response_format)

        for key, value in extra.items():
            if key in _OPENAI_STANDARD_PARAMS:
                request[key] = value
            else:
                extra_body[key] = value

        try:
            completion = await self._client.chat.completions.create(**request)
        except openai.OpenAIError as exc:
            raise LLMError(str(exc)) from exc

        choice = completion.choices[0]
        usage: Usage | None = None
        if completion.usage is not None:
            usage = Usage(
                prompt_tokens=completion.usage.prompt_tokens,
                completion_tokens=completion.usage.completion_tokens,
            )
        return ChatResponse(
            content=choice.message.content or "",
            model=completion.model,
            usage=usage,
            finish_reason=_normalise_finish_reason(choice.finish_reason),
            raw=None,
        )


def _normalise_finish_reason(
    value: str | None,
) -> Literal["stop", "length", "content_filter"] | None:
    if value in ("stop", "length", "content_filter"):
        return value
    return None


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
            f"{required} is not configured in "
            "component/config/config_<ENV>.conf"
        )
    return value or ""


def _configured_bool(
    config: ServiceConfig,
    option: str,
    override: bool,
) -> bool:
    value = config.get(_BIGMODEL_SECTION, option, fallback="")
    if value == "":
        return override
    return value.strip().lower() in {"1", "true", "yes", "on"}
