"""Validate the Kunpeng LLM provider with a live agent request.

Run from the repository root after filling ``.env``:

    python src/everos/component/llm/validate_kunpeng_provider.py
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

SRC_ROOT = Path(__file__).resolve().parents[3]
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from everos.component.llm.factory import build_llm_provider  # noqa: E402
from everos.component.llm.kunpeng_provider import KunpengProvider  # noqa: E402
from everos.component.llm.protocol import ChatMessage  # noqa: E402
from everos.config import load_settings  # noqa: E402


async def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prompt",
        default="你好，请用一句话回复 Kunpeng 连通性验证成功。",
        help="Prompt sent to Kunpeng.",
    )
    parser.add_argument(
        "--request-id",
        default=None,
        help="Optional requestId override. If omitted, provider generates one.",
    )
    parser.add_argument(
        "--session-id",
        default=None,
        help="Optional Kunpeng sessionId passed in the request body.",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=128,
        help="Per-call maxTokens override.",
    )
    parser.add_argument(
        "--env",
        choices=("stg", "prd"),
        default=None,
        help="Override ENV before reading Kunpeng service URLs.",
    )
    args = parser.parse_args()

    load_dotenv()
    if args.env is not None:
        os.environ["ENV"] = args.env
    load_settings.cache_clear()
    settings = load_settings().llm
    provider = build_llm_provider(settings)

    if not isinstance(provider, KunpengProvider):
        raise RuntimeError(
            "Configured LLM provider is not Kunpeng. Set "
            "EVEROS_LLM__PROVIDER=kunpeng in .env before running validation."
        )

    extra: dict[str, str] = {}
    if args.request_id:
        extra["request_id"] = args.request_id
    if args.session_id:
        extra["session_id"] = args.session_id

    response = await provider.chat(
        [ChatMessage(role="user", content=args.prompt)],
        max_tokens=args.max_tokens,
        **extra,
    )

    raw = response.raw or {}
    print("Kunpeng validation succeeded.")
    print(f"env: {os.environ.get('ENV', 'stg')}")
    print(f"model: {response.model}")
    print(f"finish_reason: {response.finish_reason}")
    if isinstance(raw, dict):
        print(f"code: {raw.get('code')}")
        print(f"msg: {raw.get('msg') or raw.get('message')}")
    print(f"content: {response.content}")


if __name__ == "__main__":
    asyncio.run(_main())
