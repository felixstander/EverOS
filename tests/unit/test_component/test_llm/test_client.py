"""get_llm_client — raises on missing credentials, caches on success."""

from __future__ import annotations

import importlib

import pytest
from pydantic import SecretStr

from everos.component.llm import LLMNotConfiguredError
from everos.config import Settings
from everos.config.settings import LLMSettings

_client_mod = importlib.import_module("everos.component.llm.client")


def _reset_singleton(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_client_mod, "_llm_client", None, raising=False)


def _patch_settings(
    monkeypatch: pytest.MonkeyPatch,
    *,
    api_key: str | None,
    base_url: str | None,
    llm: LLMSettings | None = None,
) -> None:
    """Stub the ``load_settings`` reference bound inside the client module."""
    cfg = Settings(
        llm=llm
        or LLMSettings(
            model="gpt-4.1-mini",
            api_key=SecretStr(api_key) if api_key is not None else None,
            base_url=base_url,
        ),
    )
    monkeypatch.setattr(_client_mod, "load_settings", lambda: cfg)


def test_raises_when_api_key_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_singleton(monkeypatch)
    _patch_settings(monkeypatch, api_key=None, base_url="https://example.test")

    with pytest.raises(LLMNotConfiguredError, match="EVEROS_LLM__API_KEY"):
        _client_mod.get_llm_client()


def test_raises_when_base_url_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_singleton(monkeypatch)
    _patch_settings(monkeypatch, api_key="sk-test", base_url=None)

    with pytest.raises(LLMNotConfiguredError, match="EVEROS_LLM__BASE_URL"):
        _client_mod.get_llm_client()


def test_returns_singleton_when_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    _reset_singleton(monkeypatch)
    _patch_settings(monkeypatch, api_key="sk-test", base_url="https://example.test")
    sentinel = object()
    monkeypatch.setattr(_client_mod, "build_llm_provider", lambda cfg: sentinel)

    first = _client_mod.get_llm_client()
    second = _client_mod.get_llm_client()

    assert first is sentinel
    assert first is second


def test_kunpeng_provider_does_not_require_api_key_or_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_singleton(monkeypatch)
    _patch_settings(
        monkeypatch,
        api_key=None,
        base_url=None,
        llm=LLMSettings(
            provider="kunpeng",
            model="m",
            api_key=None,
            base_url=None,
            kunpeng_service_id="svc",
            kunpeng_private_key=SecretStr("00"),
            kunpeng_agent_type="chat",
            kunpeng_user_id="user",
        ),
    )
    sentinel = object()
    monkeypatch.setattr(_client_mod, "build_llm_provider", lambda cfg: sentinel)

    assert _client_mod.get_llm_client() is sentinel


def test_bigmodel_provider_does_not_require_api_key_or_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _reset_singleton(monkeypatch)
    _patch_settings(
        monkeypatch,
        api_key=None,
        base_url=None,
        llm=LLMSettings(
            provider="bigmodel",
            model="m",
            api_key=None,
            base_url=None,
            bigmodel_app_key="app-key",
            bigmodel_app_secret=SecretStr("app-secret"),
            bigmodel_rsa_private_key=SecretStr("00"),
            bigmodel_scene_id="0",
        ),
    )
    sentinel = object()
    monkeypatch.setattr(_client_mod, "build_llm_provider", lambda cfg: sentinel)

    assert _client_mod.get_llm_client() is sentinel
