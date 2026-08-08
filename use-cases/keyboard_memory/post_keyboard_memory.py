#!/usr/bin/env python3
"""Post one keyboard-memory scenario into two EverOS user memories.

The source JSON keeps business metadata at the top level:
``agent_id``, ``agent_name``, ``customer_id``, ``customer_name``.

This script derives round-by-round ``POST /api/v1/memory/add`` payloads:

1. Agent memory: owner is the agent; each round includes user + assistant turns.
2. Customer memory: owner is the customer; each round includes only user turns.

Rounds are posted sequentially. Inside each round, the agent/customer requests
are sent concurrently with ``asyncio.gather``.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx
from tqdm import tqdm


DEFAULT_SOURCE = Path(__file__).with_name("source_conversation.json")
DEFAULT_BASE_URL = os.environ.get("EVEROS_BASE_URL", "http://127.0.0.1:8000/api/v1")


def build_add_rounds(source: dict[str, Any]) -> list[dict[str, dict[str, Any]]]:
    """Build per-round ``{"agent": payload, "customer": payload}`` objects."""

    required = [
        "session_id",
        "app_id",
        "project_id",
        "agent_id",
        "agent_name",
        "customer_id",
        "customer_name",
        "messages",
    ]
    missing = [key for key in required if key not in source]
    if missing:
        raise ValueError(f"source json is missing required field(s): {missing}")

    messages = source["messages"]
    if not isinstance(messages, list) or not messages:
        raise ValueError("source json field 'messages' must be a non-empty list")

    message_rounds = _split_rounds(messages)
    return [
        _build_round_payload(source, round_index, round_messages)
        for round_index, round_messages in enumerate(message_rounds, start=1)
    ]


def _split_rounds(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Split messages into rounds starting at every user turn."""

    rounds: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for msg in messages:
        role = msg.get("role")
        if role == "user":
            if current:
                rounds.append(current)
            current = [msg]
        elif current:
            current.append(msg)
        else:
            raise ValueError("source messages must start with a user-role turn")

    if current:
        rounds.append(current)

    if not rounds:
        raise ValueError("source messages contain no user-role rounds")
    return rounds


def _build_round_payload(
    source: dict[str, Any],
    round_index: int,
    round_messages: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    base = {
        "app_id": source["app_id"],
        "project_id": source["project_id"],
    }
    round_suffix = f"{round_index:03d}"
    agent_messages = [
        _owner_message(msg, source["agent_id"], source["agent_name"])
        for msg in round_messages
    ]
    customer_messages = [
        _owner_message(msg, source["customer_id"], source["customer_name"])
        for msg in round_messages
        if msg.get("role") == "user"
    ]
    if not customer_messages:
        raise ValueError(f"round {round_index} has no user-role message")

    return {
        "agent": {
            **base,
            "session_id": f"{source['session_id']}_agent",
            "round_id": round_suffix,
            "messages": agent_messages,
        },
        "customer": {
            **base,
            "session_id": f"{source['session_id']}_customer",
            "round_id": round_suffix,
            "messages": customer_messages,
        },
    }


def _owner_message(
    msg: dict[str, Any], owner_id: str, owner_name: str
) -> dict[str, Any]:
    """Copy one message, replacing only user turns with the target owner."""

    if msg["role"] != "user":
        return {
            "sender_id": msg["sender_id"],
            "sender_name": msg.get("sender_name"),
            "role": msg["role"],
            "timestamp": msg["timestamp"],
            "content": msg["content"],
        }

    return {
        "sender_id": owner_id,
        "sender_name": owner_name,
        "role": msg["role"],
        "timestamp": msg["timestamp"],
        "content": msg["content"],
    }


async def post_add(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    label: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """POST one payload to ``/memory/add`` and return a small result dict."""

    url = f"{base_url.rstrip('/')}/memory/add"

    response = await client.post(url, json=payload)
    result: dict[str, Any] = {
        "label": label,
        "status_code": response.status_code,
        "session_id": payload["session_id"],
        "message_count": len(payload["messages"]),
    }
    try:
        result["response"] = response.json()
    except json.JSONDecodeError:
        result["response"] = response.text

    response.raise_for_status()
    return result


async def run(args: argparse.Namespace) -> None:
    source = json.loads(args.source.read_text(encoding="utf-8"))
    rounds = build_add_rounds(source)

    if args.dry_run:
        print(
            json.dumps(
                {"rounds": rounds},
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    async with httpx.AsyncClient(
        timeout=args.timeout,
        trust_env=args.trust_env,
    ) as client:
        results = []
        for round_index, round_payloads in enumerate(
            tqdm(rounds, desc="Posting memory rounds", unit="round"),
            start=1,
        ):
            agent_payload = _strip_internal_fields(round_payloads["agent"])
            customer_payload = _strip_internal_fields(round_payloads["customer"])
            _print_payload(f"round_{round_index:03d}_agent", agent_payload)
            _print_payload(f"round_{round_index:03d}_customer", customer_payload)
            round_results = await asyncio.gather(
                post_add(
                    client,
                    base_url=args.base_url,
                    label=f"round_{round_index:03d}_agent",
                    payload=agent_payload,
                ),
                post_add(
                    client,
                    base_url=args.base_url,
                    label=f"round_{round_index:03d}_customer",
                    payload=customer_payload,
                ),
            )
            results.extend(round_results)

            if args.sleep_seconds > 0 and round_index < len(rounds):
                await asyncio.sleep(args.sleep_seconds)

    print(json.dumps(results, ensure_ascii=False, indent=2))


def _print_payload(label: str, payload: dict[str, Any]) -> None:
    tqdm.write(f"\n--- payload: {label} ---")
    tqdm.write(json.dumps(payload, ensure_ascii=False, indent=2))


def _strip_internal_fields(payload: dict[str, Any]) -> dict[str, Any]:
    """Remove fields used only by dry-run/debug output before POSTing."""

    return {key: value for key, value in payload.items() if key != "round_id"}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Post keyboard-memory source JSON to EverOS /memory/add twice."
    )
    parser.add_argument(
        "--source",
        type=Path,
        default=DEFAULT_SOURCE,
        help=f"Source scenario JSON. Default: {DEFAULT_SOURCE}",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="EverOS API v1 base URL. Default: env EVEROS_BASE_URL or localhost.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=300.0,
        help="HTTP timeout in seconds.",
    )
    parser.add_argument(
        "--trust-env",
        action="store_true",
        help="Use HTTP_PROXY/HTTPS_PROXY/NO_PROXY from the environment.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the per-round derived /memory/add payloads without posting.",
    )
    parser.add_argument(
        "--sleep-seconds",
        type=float,
        default=0.0,
        help="Optional delay between rounds. Agent/customer calls inside one round stay concurrent.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv or sys.argv[1:])
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
