"""BigModel embedding provider error diagnostics."""

from __future__ import annotations

import pytest

from everos.component.embedding.bigmodel_provider import BigModelEmbeddingProvider
from everos.component.embedding.protocol import EmbeddingError


async def test_embed_error_includes_raw_response_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import everos.component.embedding.bigmodel_provider as mod

    class FakeRawResponse:
        status_code = 200
        text = (
            '{"ai_content_disclaimer":"","resultCode":"10002",'
            '"resultMsg":"参数错误","success":false}'
        )

        def parse(self) -> object:
            raise ValueError("No embedding data received")

    class FakeWithRawResponse:
        async def create(self, **kwargs: object) -> FakeRawResponse:
            return FakeRawResponse()

    class FakeEmbeddings:
        with_raw_response = FakeWithRawResponse()

    class FakeOpenAIClient:
        embeddings = FakeEmbeddings()

    monkeypatch.setattr(
        mod.openai,
        "AsyncOpenAI",
        lambda **kwargs: FakeOpenAIClient(),
    )
    monkeypatch.setattr(mod, "build_bigmodel_headers", lambda **kwargs: {})

    provider = BigModelEmbeddingProvider(
        model="m",
        base_url="http://bigmodel.local/api/v1",
        app_key="app-key",
        app_secret="app-secret",
        rsa_private_key="00",
        scene_id="scene",
    )

    with pytest.raises(EmbeddingError) as exc_info:
        await provider.embed("hello")

    message = str(exc_info.value)
    assert "BigModel embedding request failed" in message
    assert "status=200" in message
    assert "resultCode=10002" in message
    assert "resultMsg=参数错误" in message


async def test_embed_allows_bigmodel_success_envelope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import everos.component.embedding.bigmodel_provider as mod

    class FakeEmbedding:
        embedding = [0.1, 0.2, 0.3, 0.4]

    class FakeData:
        data = [FakeEmbedding()]

    class FakeRawResponse:
        status_code = 200
        text = (
            '{"ai_content_disclaimer":"","resultCode":"0",'
            '"resultMsg":"成功","data":[{"embedding":[0.1,0.2,0.3,0.4]}]}'
        )

        def parse(self) -> FakeData:
            return FakeData()

    class FakeWithRawResponse:
        async def create(self, **kwargs: object) -> FakeRawResponse:
            return FakeRawResponse()

    class FakeEmbeddings:
        with_raw_response = FakeWithRawResponse()

    class FakeOpenAIClient:
        embeddings = FakeEmbeddings()

    monkeypatch.setattr(
        mod.openai,
        "AsyncOpenAI",
        lambda **kwargs: FakeOpenAIClient(),
    )
    monkeypatch.setattr(mod, "build_bigmodel_headers", lambda **kwargs: {})

    provider = BigModelEmbeddingProvider(
        model="m",
        base_url="http://bigmodel.local/api/v1",
        app_key="app-key",
        app_secret="app-secret",
        rsa_private_key="00",
        scene_id="scene",
        dim=3,
    )

    assert await provider.embed("hello") == [0.1, 0.2, 0.3]
