"""Validate the BigModel provider with a live chat-completions request.

Run from the repository root after selecting BigModel and filling model/auth
values in ``.env``. Gateway URLs come from
``component/config/config_<ENV>.conf``.

    python src/everos/component/llm/validate_bigmodel_provider.py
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

from everos.component.llm.bigmodel_provider import BigModelProvider  # noqa: E402
from everos.component.llm.factory import build_llm_provider  # noqa: E402
from everos.component.llm.protocol import ChatMessage  # noqa: E402
from everos.config import load_settings  # noqa: E402


async def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prompt",
        default="你好，请用一句话回复 BigModel 连通性验证成功。",
        help="Prompt sent to BigModel.",
    )
    parser.add_argument(
        "--max-tokens",
        type=int,
        default=128,
        help="Per-call max_tokens override.",
    )
    parser.add_argument(
        "--env",
        choices=("stg", "prd"),
        default=None,
        help="Override ENV before reading BigModel service config.",
    )
    args = parser.parse_args()

    load_dotenv()
    if args.env is not None:
        os.environ["ENV"] = args.env
    load_settings.cache_clear()
    settings = load_settings().llm
    provider = build_llm_provider(settings)

    if not isinstance(provider, BigModelProvider):
        raise RuntimeError(
            "Configured LLM provider is not BigModel. Set "
            "EVEROS_LLM__PROVIDER=bigmodel in .env before running validation."
        )

    response = await provider.chat(
        [ChatMessage(role="user", content=args.prompt)],
        max_tokens=args.max_tokens,
    )
    print("BigModel validation succeeded.")
    print(f"env: {os.environ.get('ENV', 'stg')}")
    print(f"model: {response.model}")
    print(f"finish_reason: {response.finish_reason}")
    print(f"content: {response.content}")


if __name__ == "__main__":
    asyncio.run(_main())
