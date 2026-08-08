"""OpenAIProvider request-shaping tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from everos.component.llm.openai_provider import OpenAIProvider
from everos.component.llm.protocol import ChatMessage


class _FakeCompletions:
    def __init__(self) -> None:
        self.last_request: dict[str, Any] | None = None

    async def create(self, **request: Any) -> Any:
        self.last_request = request
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok"),
                    finish_reason="stop",
                )
            ],
            model="fake-model",
            usage=None,
        )


class _FakeClient:
    def __init__(self) -> None:
        self.completions = _FakeCompletions()
        self.chat = SimpleNamespace(completions=self.completions)


async def test_openai_provider_sends_reasoning_disabled_by_default(
    monkeypatch,
) -> None:
    fake_client = _FakeClient()

    monkeypatch.setattr(
        "everos.component.llm.openai_provider.openai.AsyncOpenAI",
        lambda **_: fake_client,
    )

    provider = OpenAIProvider(model="m", api_key="k", base_url="https://x")
    await provider.chat([ChatMessage(role="user", content="ping")])

    assert fake_client.completions.last_request is not None
    assert fake_client.completions.last_request["extra_body"] == {
        "reasoning": {"enabled": False}
    }


async def test_openai_provider_can_enable_reasoning(monkeypatch) -> None:
    fake_client = _FakeClient()

    monkeypatch.setattr(
        "everos.component.llm.openai_provider.openai.AsyncOpenAI",
        lambda **_: fake_client,
    )

    provider = OpenAIProvider(
        model="m",
        api_key="k",
        base_url="https://x",
        enable_thinking=True,
    )
    await provider.chat([ChatMessage(role="user", content="ping")])

    assert fake_client.completions.last_request is not None
    assert fake_client.completions.last_request["extra_body"] == {
        "reasoning": {"enabled": True}
    }
