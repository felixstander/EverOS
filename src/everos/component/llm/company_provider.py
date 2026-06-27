"""Company-internal LLM provider for everos.

Wraps ``openai.AsyncOpenAI`` with KunPeng-signature auth headers and
extra_body support for the company's internal OpenAI-compatible endpoint.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import openai

from .protocol import ChatMessage, ChatResponse, LLMError, Usage

# ── OpenAI standard parameters (everything else goes into extra_body) ──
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
    "timeout",
    "max_retries",
}


class CompanyLLMProvider:
    """Company-internal OpenAI-compatible LLM provider.

    Authentication is done via :class:`KunPengSignatureAuth` which
    generates per-request signature headers based on ``user_id``.

    Non-standard parameters are automatically routed to
    ``extra_body`` so the company's backend receives them.
    """

    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        user_id: str,
        request_id: str | None = None,
        timeout: float = 60.0,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        enable_thinking: bool = False,
    ) -> None:
        self._model = model
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._enable_thinking = enable_thinking
        self._request_id = request_id

        # ── lazy import of company-specific modules ─────────────────────
        # These modules live in the same package so they can be dropped in
        # without touching the rest of everos.
        try:
            from .auth_helper import KunPengSignatureAuth
        except ImportError as exc:
            raise ImportError(
                "CompanyLLMProvider requires auth_helper.py in "
                "everos/component/llm/ (sibling of this file). "
                "Place your KunPengSignatureAuth implementation there."
            ) from exc

        auth = KunPengSignatureAuth(user_id)
        default_headers: dict[str, str] = auth.extra_headers

        # ── optional custom HTTP client ─────────────────────────────────
        http_client = None
        try:
            from .hooked_client import get_hooked_client

            http_client = get_hooked_client()
        except ImportError:
            pass  # fallback to openai's default async client

        client_kwargs: dict[str, Any] = {
            "api_key": "",
            "base_url": base_url.rstrip("/"),
            "timeout": timeout,
            "default_headers": default_headers,
        }
        if http_client is not None:
            client_kwargs["http_client"] = http_client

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
        extra_body: dict[str, Any] = {"enable_thinking": self._enable_thinking}

        req_id = extra.pop("request_id", None) or self._request_id
        if req_id is not None:
            extra_body["request_id"] = req_id

        request: dict[str, Any] = {
            "model": model or self._model,
            "messages": [m.model_dump() for m in messages],
            "temperature": (
                temperature if temperature is not None else self._temperature
            ),
            "extra_body": extra_body,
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
