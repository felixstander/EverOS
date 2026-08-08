"""Factory for building an embedding provider from :class:`EmbeddingSettings`."""

from __future__ import annotations

from everos.component.model_timing import TimedEmbeddingProvider
from everos.config import EmbeddingSettings

from .bigmodel_provider import BigModelEmbeddingProvider
from .kunpeng_provider import KunpengEmbeddingProvider
from .openai_provider import OpenAIEmbeddingProvider
from .protocol import EmbeddingProvider

# Vector dim for the LanceDB index column — see ``17_lancedb_tables_design.md``.
_DEFAULT_DIM = 1024


def build_embedding_provider(
    settings: EmbeddingSettings,
    *,
    dim: int = _DEFAULT_DIM,
) -> EmbeddingProvider:
    """Build an OpenAI-compatible embedding provider from settings.

    Args:
        settings: The :class:`EmbeddingSettings` slice from
            :func:`everos.config.load_settings`.
        dim: Target vector dimension; defaults to 1024 to match the
            LanceDB ``vector`` column shape.

    Returns:
        An :class:`EmbeddingProvider` ready to call ``embed`` /
        ``embed_batch``.

    Raises:
        ValueError: If required provider-specific settings are unset.
    """
    if settings.provider == "kunpeng":
        if not settings.kunpeng_user_id:
            raise ValueError(
                "Kunpeng embedding user_id is not configured "
                "(set EVEROS_EMBEDDING__KUNPENG_USER_ID)"
            )
        return _timed(
            KunpengEmbeddingProvider(
                service_id=settings.kunpeng_service_id,
                private_key=(
                    settings.kunpeng_private_key.get_secret_value()
                    if settings.kunpeng_private_key is not None
                    else None
                ),
                agent_type=settings.kunpeng_agent_type,
                user_id=settings.kunpeng_user_id,
                model=settings.model,
                dim=dim,
                timeout=settings.timeout_seconds,
                max_concurrent=settings.max_concurrent,
            ),
            provider="kunpeng",
            model=settings.model,
        )

    if settings.provider == "bigmodel":
        if not settings.model:
            raise ValueError(
                "BigModel embedding model is not configured "
                "(set EVEROS_EMBEDDING__MODEL)"
            )
        return _timed(
            BigModelEmbeddingProvider(
                model=settings.model,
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
                request_id=settings.request_id,
                embedding_format=settings.bigmodel_embedding_format,
                dim=dim,
                timeout=settings.timeout_seconds,
                max_retries=settings.max_retries,
                max_concurrent=settings.max_concurrent,
            ),
            provider="bigmodel",
            model=settings.model,
        )

    if not settings.model:
        raise ValueError(
            "Embedding model is not configured "
            "(set EVEROS_EMBEDDING__MODEL or [embedding] model in user toml)"
        )
    api_key = settings.api_key.get_secret_value() if settings.api_key else ""
    if not api_key:
        raise ValueError(
            "Embedding api_key is not configured (set EVEROS_EMBEDDING__API_KEY)"
        )
    if not settings.base_url:
        raise ValueError(
            "Embedding base_url is not configured (set EVEROS_EMBEDDING__BASE_URL)"
        )
    return _timed(
        OpenAIEmbeddingProvider(
            model=settings.model,
            api_key=api_key,
            base_url=settings.base_url,
            dim=dim,
            timeout=settings.timeout_seconds,
            max_retries=settings.max_retries,
            batch_size=settings.batch_size,
            max_concurrent=settings.max_concurrent,
        ),
        provider=settings.provider,
        model=settings.model,
    )


def _timed(
    inner: EmbeddingProvider,
    *,
    provider: str,
    model: str | None,
) -> EmbeddingProvider:
    return TimedEmbeddingProvider(inner, provider=provider, model=model)
