"""Kunpeng LLM provider using direct async HTTP calls."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Literal

import httpx

from everos.component.config.service_config import ServiceConfig
from everos.component.kunpeng_auth import KunpengAuthClient, KunpengAuthError
from everos.component.request_context import get_current_request_id
from everos.core.observability.tracing import gen_request_id

from .protocol import ChatMessage, ChatResponse, LLMError, Usage

_KUNPENG_SECTION = "kunpeng"


class KunpengProvider:
    """Kunpeng chat provider backed by ``httpx.AsyncClient``."""

    def __init__(
        self,
        *,
        service_id: str | None = None,
        private_key: str | None = None,
        agent_type: str | None = None,
        user_id: str,
        model: str,
        timeout: float = 60.0,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        env: str | None = None,
    ) -> None:
        config = ServiceConfig(env)
        self._chat_url = config.get("kunpeng", "chat_url")
        self._task_url = config.get("kunpeng", "task_url")
        self._service_id = _configured(
            config,
            "llm_service_id",
            service_id,
            required="Kunpeng LLM service_id",
        )
        private_key = _configured(
            config,
            "llm_private_key",
            private_key,
            required="Kunpeng LLM private_key",
        )
        self._agent_type = _configured(
            config,
            "llm_agent_type",
            agent_type,
            required="Kunpeng LLM agent_type",
        )
        self._user_id = user_id
        self._model = model
        self._timeout = timeout
        self._temperature = temperature
        self._max_tokens = max_tokens
        self._auth = KunpengAuthClient(
            token_url=config.get("kunpeng", "token_url"),
            service_id=self._service_id,
            private_key=private_key,
            timeout=timeout,
        )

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
        token = await self._access_token()
        effective_max = max_tokens if max_tokens is not None else self._max_tokens
        payload: dict[str, Any] = {
            "userId": self._user_id,
            "question": _last_user_text(messages),
        }
        session_id = extra.pop("session_id", None) or extra.pop("sessionId", None)
        if session_id:
            payload["sessionId"] = session_id
        payload["requestId"] = (
            extra.pop("request_id", None)
            or extra.pop("requestId", None)
            or get_current_request_id()
            or gen_request_id()
        )
        if model is not None:
            payload["model"] = model
        if temperature is not None and temperature != self._temperature:
            payload["temperature"] = temperature
        if effective_max is not None:
            payload["maxTokens"] = effective_max
        if response_format is not None:
            payload["response_format"] = dict(response_format)
        payload.update(extra)

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                data = await self._post_agent(
                    client,
                    payload,
                    token,
                )
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMError(str(exc)) from exc

        content = _extract_content(data)
        usage = _extract_usage(data)
        return ChatResponse(
            content=content,
            model=str(_lookup(data, "model") or model or self._model),
            usage=usage,
            finish_reason=_normalise_finish_reason(_extract_finish_reason(data)),
            raw=data if isinstance(data, dict) else None,
        )

    async def _access_token(self) -> str:
        try:
            return await self._auth.get_access_token()
        except KunpengAuthError as exc:
            raise LLMError(str(exc)) from exc

    async def _post_agent(
        self,
        client: httpx.AsyncClient,
        payload: dict[str, Any],
        access_token: str,
    ) -> Any:
        headers = self._auth.build_headers(access_token=access_token)
        response = await client.post(
            self._agent_url(),
            json=payload,
            headers=headers,
        )
        response.raise_for_status()
        data = response.json()
        if _needs_token_refresh(data):
            self._auth.invalidate_access_token()
            fresh_token = await self._access_token()
            headers = self._auth.build_headers(access_token=fresh_token)
            response = await client.post(
                self._agent_url(),
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
            data = response.json()
        return data

    def _agent_url(self) -> str:
        return self._chat_url if self._agent_type == "chat" else self._task_url


def _last_user_text(messages: list[ChatMessage]) -> str:
    for message in reversed(messages):
        if message.role == "user":
            if isinstance(message.content, str):
                return message.content
            return "\n".join(
                part.text
                for part in message.content
                if getattr(part, "type", None) == "text"
            )
    return ""


def _extract_content(data: Any) -> str:
    value = _lookup(data, "data", "answer")
    if value is None:
        value = _lookup(data, "answer")
    if value is None:
        value = _lookup(data, "data", "output")
    if value is None:
        value = _lookup(data, "content")
    if value is None:
        value = _lookup(data, "result")
    return _stringify_content(value)


def _stringify_content(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _extract_usage(data: Any) -> Usage | None:
    usage = _lookup(data, "usage")
    if not isinstance(usage, dict):
        usage = _lookup(data, "data", "usage")
    if not isinstance(usage, dict):
        return None
    return Usage(
        prompt_tokens=usage.get("prompt_tokens") or usage.get("promptTokens"),
        completion_tokens=usage.get("completion_tokens")
        or usage.get("completionTokens"),
    )


def _extract_finish_reason(data: Any) -> Any:
    return _lookup(data, "finish_reason")


def _needs_token_refresh(data: Any) -> bool:
    code = _lookup(data, "code")
    return code in (91021, 91026, 91027, 91028)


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


def _normalise_finish_reason(
    value: Any,
) -> Literal["stop", "length", "content_filter"] | None:
    if value in ("stop", "length", "content_filter"):
        return value
    return None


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
