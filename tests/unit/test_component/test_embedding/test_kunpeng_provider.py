"""Kunpeng embedding provider HTTP payload and response parsing."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from everos.component.embedding.kunpeng_provider import KunpengEmbeddingProvider


def _patch_httpx(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[httpx.Request], httpx.Response],
) -> None:
    transport = httpx.MockTransport(handler)
    import everos.component.embedding.kunpeng_provider as mod

    real_cls = httpx.AsyncClient

    def factory(*args: object, **kwargs: object) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_cls(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(mod.httpx, "AsyncClient", factory)


async def test_embed_payload_and_response_parsing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["headers"] = dict(req.headers)
        seen["body"] = json.loads(req.content)
        return httpx.Response(
            200,
            json={"data": {"vectors": [[0.1, 0.2, 0.3]]}},
        )

    monkeypatch.setenv("KUNPENG_EMBEDDING_URL", "http://kunpeng.local/api/task")
    _patch_httpx(monkeypatch, handler)
    provider = KunpengEmbeddingProvider(
        service_id="svc",
        private_key="00",
        agent_type="embedding",
        user_id="user-1",
        model="m",
        dim=2,
    )

    async def fake_token() -> str:
        return "token-1"

    monkeypatch.setattr(provider._auth, "get_access_token", fake_token)
    vector = await provider.embed("hello")

    assert seen["url"] == "http://kunpeng.local/api/task"
    headers = seen["headers"]
    assert isinstance(headers, dict)
    assert headers["accesstoken"] == "token-1"
    body = seen["body"]
    assert isinstance(body, dict)
    assert body["serviceId"] == "svc"
    assert body["agentType"] == "embedding"
    assert body["userId"] == "user-1"
    assert body["accessToken"] == "token-1"
    assert body["sentences"] == ["hello"]
    assert vector == [0.1, 0.2]


async def test_embed_batch_sends_sentences_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_bodies: list[dict[str, object]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_bodies.append(json.loads(req.content))
        return httpx.Response(
            200,
            json={"data": {"vectors": [[0.1, 0.2], [0.3, 0.4]]}},
        )

    monkeypatch.setenv("KUNPENG_EMBEDDING_URL", "http://kunpeng.local/api/task")
    _patch_httpx(monkeypatch, handler)
    provider = KunpengEmbeddingProvider(
        service_id="svc",
        private_key="00",
        agent_type="embedding",
        user_id="user-1",
        dim=2,
    )

    async def fake_token() -> str:
        return "token-1"

    monkeypatch.setattr(provider._auth, "get_access_token", fake_token)
    vectors = await provider.embed_batch(["hello", "world"])

    assert len(seen_bodies) == 1
    assert seen_bodies[0]["sentences"] == ["hello", "world"]
    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
