"""Kunpeng LLM provider HTTP payload and response parsing."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from everos.component.llm import ChatMessage
from everos.component.llm.kunpeng_provider import KunpengProvider


def test_uses_env_to_select_service_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ENV", "stg")
    monkeypatch.delenv("KUNPENG_CHAT_URL", raising=False)
    monkeypatch.delenv("KUNPENG_TASK_URL", raising=False)
    monkeypatch.delenv("KUNPENG_TOKEN_URL", raising=False)

    provider = KunpengProvider(
        service_id="svc",
        private_key="00",
        agent_type="chat",
        user_id="user-1",
        model="m",
    )

    assert provider._chat_url == "http://ksp-api-gateway.unihub-stg.paic.com.cn/api/chat"


def _patch_httpx(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    transport = httpx.MockTransport(handler)
    import everos.component.llm.kunpeng_provider as mod

    real_cls = httpx.AsyncClient

    def factory(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_cls(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(mod.httpx, "AsyncClient", factory)


async def test_chat_payload_and_response_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["headers"] = dict(req.headers)
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {"answer": "pong"},
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        )

    monkeypatch.setenv("KUNPENG_CHAT_URL", "http://kunpeng.local/api/chat")
    _patch_httpx(monkeypatch, handler)
    provider = KunpengProvider(
        service_id="svc",
        private_key="00",
        agent_type="chat",
        user_id="user-1",
        model="m",
    )

    async def fake_token() -> str:
        return "token-1"

    def fake_headers(access_token: str | None = None) -> dict[str, str]:
        return {
            "serviceId": "svc",
            "openApiRequestTime": "123",
            "openApiSignature": "sig",
            "accessToken": access_token or "",
        }

    monkeypatch.setattr(provider._auth, "get_access_token", fake_token)
    monkeypatch.setattr(provider._auth, "build_headers", fake_headers)
    response = await provider.chat(
        [ChatMessage(role="user", content="ping")],
        request_id="req-1",
    )

    assert seen["url"] == "http://kunpeng.local/api/chat"
    headers = seen["headers"]
    assert isinstance(headers, dict)
    assert headers["accesstoken"] == "token-1"
    assert headers["serviceid"] == "svc"
    assert headers["openapirequesttime"] == "123"
    assert headers["openapisignature"] == "sig"
    body = seen["body"]
    assert isinstance(body, dict)
    assert body["userId"] == "user-1"
    assert body["requestId"] == "req-1"
    assert body["question"] == "ping"
    assert "serviceId" not in body
    assert "agentType" not in body
    assert "accessToken" not in body
    assert response.content == "pong"
    assert response.model == "m"
    assert response.usage is not None
    assert response.usage.prompt_tokens == 1
    assert response.usage.completion_tokens == 2
    assert response.finish_reason is None


async def test_chat_generates_request_id_when_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"code": 200, "data": {"answer": "pong"}})

    monkeypatch.setenv("KUNPENG_CHAT_URL", "http://kunpeng.local/api/chat")
    _patch_httpx(monkeypatch, handler)
    import everos.component.llm.kunpeng_provider as mod

    monkeypatch.setattr(mod, "gen_request_id", lambda: "generated-req")
    provider = KunpengProvider(
        service_id="svc",
        private_key="00",
        agent_type="chat",
        user_id="user-1",
        model="m",
    )

    async def fake_token() -> str:
        return "token-1"

    def fake_headers(access_token: str | None = None) -> dict[str, str]:
        return {"accessToken": access_token or ""}

    monkeypatch.setattr(provider._auth, "get_access_token", fake_token)
    monkeypatch.setattr(provider._auth, "build_headers", fake_headers)

    await provider.chat([ChatMessage(role="user", content="ping")])

    body = seen["body"]
    assert isinstance(body, dict)
    assert body["requestId"] == "generated-req"


async def test_chat_prefers_data_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "code": 200,
                "msg": "success",
                "data": {"answer": "real answer"},
            },
        )

    monkeypatch.setenv("KUNPENG_CHAT_URL", "http://kunpeng.local/api/chat")
    _patch_httpx(monkeypatch, handler)
    provider = KunpengProvider(
        service_id="svc",
        private_key="00",
        agent_type="chat",
        user_id="user-1",
        model="m",
    )

    async def fake_token() -> str:
        return "token-1"

    def fake_headers(access_token: str | None = None) -> dict[str, str]:
        return {"accessToken": access_token or ""}

    monkeypatch.setattr(provider._auth, "get_access_token", fake_token)
    monkeypatch.setattr(provider._auth, "build_headers", fake_headers)
    response = await provider.chat([ChatMessage(role="user", content="ping")])

    assert response.content == "real answer"


async def test_chat_serializes_structured_data_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {"answer": {"购买意向": "未提及", "理由": "未询问"}},
            },
        )

    monkeypatch.setenv("KUNPENG_CHAT_URL", "http://kunpeng.local/api/chat")
    _patch_httpx(monkeypatch, handler)
    provider = KunpengProvider(
        service_id="svc",
        private_key="00",
        agent_type="chat",
        user_id="user-1",
        model="m",
    )

    async def fake_token() -> str:
        return "token-1"

    def fake_headers(access_token: str | None = None) -> dict[str, str]:
        return {"accessToken": access_token or ""}

    monkeypatch.setattr(provider._auth, "get_access_token", fake_token)
    monkeypatch.setattr(provider._auth, "build_headers", fake_headers)
    response = await provider.chat([ChatMessage(role="user", content="ping")])

    assert response.content == '{"购买意向": "未提及", "理由": "未询问"}'


async def test_chat_refreshes_expired_access_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_tokens: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        token = req.headers.get("accessToken")
        seen_tokens.append(token)
        if token == "expired-token":
            return httpx.Response(200, json={"code": 91027, "msg": "expired"})
        return httpx.Response(200, json={"code": 200, "data": {"answer": "ok"}})

    monkeypatch.setenv("KUNPENG_CHAT_URL", "http://kunpeng.local/api/chat")
    _patch_httpx(monkeypatch, handler)
    provider = KunpengProvider(
        service_id="svc",
        private_key="00",
        agent_type="chat",
        user_id="user-1",
        model="m",
    )

    tokens = iter(["expired-token", "fresh-token"])

    async def fake_token() -> str:
        return next(tokens)

    def fake_headers(access_token: str | None = None) -> dict[str, str]:
        return {"accessToken": access_token or ""}

    invalidated: list[bool] = []

    def fake_invalidate() -> None:
        invalidated.append(True)

    monkeypatch.setattr(provider._auth, "get_access_token", fake_token)
    monkeypatch.setattr(provider._auth, "build_headers", fake_headers)
    monkeypatch.setattr(provider._auth, "invalidate_access_token", fake_invalidate)

    response = await provider.chat([ChatMessage(role="user", content="ping")])

    assert response.content == "ok"
    assert seen_tokens == ["expired-token", "fresh-token"]
    assert invalidated == [True]
