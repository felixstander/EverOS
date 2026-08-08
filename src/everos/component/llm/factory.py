"""Factory for building an LLM provider from :class:`LLMSettings`."""

from __future__ import annotations

from everos.component.model_timing import TimedLLMClient
from everos.config import LLMSettings

from .bigmodel_provider import BigModelProvider
from .company_provider import CompanyLLMProvider
from .kunpeng_provider import KunpengProvider
from .openai_provider import OpenAIProvider
from .protocol import LLMClient


def build_llm_provider(settings: LLMSettings) -> LLMClient:
    if settings.provider == "kunpeng":
        if not settings.kunpeng_user_id:
            raise ValueError(
                "Kunpeng LLM user_id is not configured "
                "(set EVEROS_LLM__KUNPENG_USER_ID)"
            )
        return _timed(
            KunpengProvider(
                service_id=settings.kunpeng_service_id,
                private_key=(
                    settings.kunpeng_private_key.get_secret_value()
                    if settings.kunpeng_private_key is not None
                    else None
                ),
                agent_type=settings.kunpeng_agent_type,
                user_id=settings.kunpeng_user_id,
                model=settings.model,
                timeout=settings.timeout,
                temperature=settings.temperature,
                max_tokens=settings.max_tokens,
            ),
            provider="kunpeng",
            model=settings.model,
        )

    if settings.provider == "bigmodel":
        model = None if settings.model == LLMSettings().model else settings.model
        if not model:
            raise ValueError(
                "BigModel LLM model is not configured "
                "(set EVEROS_LLM__MODEL)"
            )
        return _timed(
            BigModelProvider(
                model=model,
                api_key=(
                    settings.api_key.get_secret_value()
                    if settings.api_key is not None
                    else ""
                ),
                base_url=settings.base_url,
                app_key=settings.bigmodel_app_key,
                app_secret=(
                    settings.bigmodel_app_secret.get_secret_value()
                    if settings.bigmodel_app_secret is not None
                    else None
                ),
                rsa_private_key=(
                    settings.bigmodel_rsa_private_key.get_secret_value()
                    if settings.bigmodel_rsa_private_key is not None
                    else None
                ),
                scene_id=settings.bigmodel_scene_id,
                stream=settings.bigmodel_stream,
                timeout=settings.timeout,
                temperature=settings.temperature,
                max_tokens=settings.max_tokens,
            ),
            provider="bigmodel",
            model=model,
        )

    if settings.provider == "company":
        if not settings.base_url:
            raise ValueError(
                "Company LLM base_url is not configured "
                "(set EVEROS_LLM__BASE_URL or [llm] base_url in user toml)"
            )
        if not settings.user_id:
            raise ValueError(
                "Company LLM user_id is not configured "
                "(set EVEROS_LLM__USER_ID or [llm] user_id in user toml)"
            )
        return _timed(
            CompanyLLMProvider(
                model=settings.model,
                base_url=settings.base_url,
                user_id=settings.user_id,
                request_id=settings.request_id,
                timeout=settings.timeout,
                temperature=settings.temperature,
                max_tokens=settings.max_tokens,
                enable_thinking=settings.enable_thinking,
            ),
            provider="company",
            model=settings.model,
        )

    api_key = settings.api_key.get_secret_value() if settings.api_key else ""
    if not api_key:
        raise ValueError(
            "LLM api_key is not configured "
            "(set EVEROS_LLM__API_KEY or [llm] api_key in user toml)"
        )
    if not settings.base_url:
        raise ValueError(
            "LLM base_url is not configured "
            "(set EVEROS_LLM__BASE_URL or [llm] base_url in user toml)"
        )
    return _timed(
        OpenAIProvider(
            model=settings.model,
            api_key=api_key,
            base_url=settings.base_url,
            timeout=settings.timeout,
            temperature=settings.temperature,
            max_tokens=settings.max_tokens,
            enable_thinking=settings.enable_thinking,
        ),
        provider=settings.provider,
        model=settings.model,
    )


def _timed(client: LLMClient, *, provider: str, model: str | None) -> LLMClient:
    return TimedLLMClient(client, provider=provider, model=model)
