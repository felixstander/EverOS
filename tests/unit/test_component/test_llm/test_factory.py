"""``build_llm_provider`` — settings validation + provider build."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from everos.component.llm import build_llm_provider
from everos.component.llm.bigmodel_provider import BigModelProvider
from everos.component.llm.kunpeng_provider import KunpengProvider
from everos.component.llm.openai_provider import OpenAIProvider
from everos.component.model_timing import TimedLLMClient
from everos.config.settings import LLMSettings


def test_raises_when_api_key_missing() -> None:
    s = LLMSettings(model="m", api_key=None, base_url="https://x")
    with pytest.raises(ValueError, match="EVEROS_LLM__API_KEY"):
        build_llm_provider(s)


def test_raises_when_api_key_empty() -> None:
    s = LLMSettings(model="m", api_key=SecretStr(""), base_url="https://x")
    with pytest.raises(ValueError, match="EVEROS_LLM__API_KEY"):
        build_llm_provider(s)


def test_raises_when_base_url_missing() -> None:
    s = LLMSettings(model="m", api_key=SecretStr("k"), base_url=None)
    with pytest.raises(ValueError, match="EVEROS_LLM__BASE_URL"):
        build_llm_provider(s)


def test_builds_openai_provider() -> None:
    s = LLMSettings(model="m", api_key=SecretStr("k"), base_url="https://x")
    p = build_llm_provider(s)
    assert isinstance(p, TimedLLMClient)
    assert isinstance(p.__wrapped__, OpenAIProvider)


def test_builds_bigmodel_provider_without_base_url_or_api_key() -> None:
    s = LLMSettings(
        provider="bigmodel",
        model="m",
        api_key=None,
        base_url=None,
        bigmodel_app_key="app-key",
        bigmodel_app_secret=SecretStr("app-secret"),
        bigmodel_rsa_private_key=SecretStr("00"),
        bigmodel_scene_id="0",
    )
    p = build_llm_provider(s)
    assert isinstance(p, TimedLLMClient)
    assert isinstance(p.__wrapped__, BigModelProvider)


def test_builds_kunpeng_provider_without_base_url_or_api_key() -> None:
    s = LLMSettings(
        provider="kunpeng",
        model="m",
        api_key=None,
        base_url=None,
        kunpeng_service_id="svc",
        kunpeng_private_key=SecretStr("00"),
        kunpeng_agent_type="chat",
        kunpeng_user_id="user",
    )
    p = build_llm_provider(s)
    assert isinstance(p, TimedLLMClient)
    assert isinstance(p.__wrapped__, KunpengProvider)
