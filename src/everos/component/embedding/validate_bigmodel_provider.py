"""Validate the BigModel embedding provider with a live request.

Run from the repository root after selecting BigModel and filling model/auth
values in ``.env``. Gateway URLs come from
``component/config/config_<ENV>.conf``.

    python src/everos/component/embedding/validate_bigmodel_provider.py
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

from everos.component.embedding.bigmodel_provider import (  # noqa: E402
    BigModelEmbeddingProvider,
)
from everos.component.embedding.factory import build_embedding_provider  # noqa: E402
from everos.config import load_settings  # noqa: E402


async def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--text",
        default="你好",
        help="Text sent to BigModel embedding.",
    )
    parser.add_argument(
        "--dim",
        type=int,
        default=1024,
        help="Client-side vector dimension cap.",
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
    settings = load_settings().embedding
    provider = build_embedding_provider(settings, dim=args.dim)

    if not isinstance(provider, BigModelEmbeddingProvider):
        raise RuntimeError(
            "Configured embedding provider is not BigModel. Set "
            "EVEROS_EMBEDDING__PROVIDER=bigmodel in .env before validation."
        )

    vector = await provider.embed(args.text)
    print("BigModel embedding validation succeeded.")
    print(f"env: {os.environ.get('ENV', 'stg')}")
    print(f"dimension: {len(vector)}")
    print(f"preview: {vector[:3]}")


if __name__ == "__main__":
    asyncio.run(_main())
