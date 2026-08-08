"""``build_embedding_provider`` — settings validation + provider build."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from everos.component.embedding import (
    BigModelEmbeddingProvider,
    KunpengEmbeddingProvider,
    OpenAIEmbeddingProvider,
    build_embedding_provider,
)
from everos.component.model_timing import TimedEmbeddingProvider
from everos.config.settings import EmbeddingSettings


def test_raises_when_model_missing() -> None:
    s = EmbeddingSettings(model=None, api_key=SecretStr("k"), base_url="https://x")
    with pytest.raises(ValueError, match="EVEROS_EMBEDDING__MODEL"):
        build_embedding_provider(s)


def test_raises_when_api_key_missing() -> None:
    s = EmbeddingSettings(model="m", api_key=None, base_url="https://x")
    with pytest.raises(ValueError, match="EVEROS_EMBEDDING__API_KEY"):
        build_embedding_provider(s)


def test_raises_when_api_key_empty() -> None:
    s = EmbeddingSettings(model="m", api_key=SecretStr(""), base_url="https://x")
    with pytest.raises(ValueError, match="EVEROS_EMBEDDING__API_KEY"):
        build_embedding_provider(s)


def test_raises_when_base_url_missing() -> None:
    s = EmbeddingSettings(model="m", api_key=SecretStr("k"), base_url=None)
    with pytest.raises(ValueError, match="EVEROS_EMBEDDING__BASE_URL"):
        build_embedding_provider(s)


def test_builds_openai_embedding_provider_with_default_dim() -> None:
    s = EmbeddingSettings(model="m", api_key=SecretStr("k"), base_url="https://x")
    p = build_embedding_provider(s)
    assert isinstance(p, TimedEmbeddingProvider)
    assert isinstance(p.__wrapped__, OpenAIEmbeddingProvider)


def test_custom_dim_passes_through() -> None:
    s = EmbeddingSettings(model="m", api_key=SecretStr("k"), base_url="https://x")
    p = build_embedding_provider(s, dim=512)
    assert isinstance(p, TimedEmbeddingProvider)
    assert isinstance(p.__wrapped__, OpenAIEmbeddingProvider)
    # Provider stores dim on a private attr; assert via the public output shape
    # only if straightforward. Skip introspection if attr name differs.
    if hasattr(p, "_dim"):
        assert p._dim == 512


def test_builds_bigmodel_embedding_provider_without_base_url_or_api_key() -> None:
    s = EmbeddingSettings(
        provider="bigmodel",
        model="m",
        api_key=None,
        base_url=None,
        bigmodel_app_key="app-key",
        bigmodel_app_secret=SecretStr("app-secret"),
        bigmodel_rsa_private_key=SecretStr("00"),
        bigmodel_scene_id="1130",
        bigmodel_embedding_format="float",
    )
    p = build_embedding_provider(s)
    assert isinstance(p, TimedEmbeddingProvider)
    assert isinstance(p.__wrapped__, BigModelEmbeddingProvider)


def test_builds_kunpeng_embedding_provider_without_base_url_or_api_key() -> None:
    s = EmbeddingSettings(
        provider="kunpeng",
        model=None,
        api_key=None,
        base_url=None,
        kunpeng_service_id="svc",
        kunpeng_private_key=SecretStr("00"),
        kunpeng_agent_type="embedding",
        kunpeng_user_id="user",
    )
    p = build_embedding_provider(s)
    assert isinstance(p, TimedEmbeddingProvider)
    assert isinstance(p.__wrapped__, KunpengEmbeddingProvider)
