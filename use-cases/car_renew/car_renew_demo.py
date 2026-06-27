#!/usr/bin/env python3
"""
Car Renewal × EverOS Integration Demo

Demonstrates how EverOS memorizes a multi-turn car-insurance renewal
negotiation. Each turn (agent reply + customer response) is pushed to
the EverOS /api/v1/memory/add endpoint with app_id/project_id/session_id
scoping. The script loads the conversation from a JSON fixture so the
same data can be replayed into any EverOS instance.

Usage:
    export EVEROS_BASE_URL=http://127.0.0.1:8000/api/v1
    python use-cases/car_renew/car_renew_demo.py

    # Dry-run without sending anything
    python use-cases/car_renew/car_renew_demo.py --dry-run

    # Send conversation and then run next-day search queries
    python use-cases/car_renew/car_renew_demo.py --search

    # Run only the search queries (conversation already stored)
    python use-cases/car_renew/car_renew_demo.py --search-only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

try:
    import httpx
except ImportError as exc:
    print(f"httpx not installed: {exc}. Run: uv pip install httpx")
    sys.exit(1)


NEXT_DAY_QUERIES: list[str] = [
    "王先生有几个小孩",
    "王先生车险最后成交价格是多少",
    "王先生买的健康险包含哪些保障",
    "王先生父亲今年多大年纪",
    "王先生对哪些赠品比较感兴趣",
    "王先生之前为什么觉得车险贵",
    "王先生家里人最近身体怎么样",
    "王先生的小孩有没有感冒发烧",
    "王先生车险里三者险保额是多少",
    "王先生之前有没有出过险",
]


class EverOSClient:
    """Minimal async client for EverOS v1 memory endpoints."""

    def __init__(self, base_url: str, api_key: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._client = httpx.AsyncClient(timeout=30.0)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def health_check(self) -> bool:
        try:
            health_url = self.base_url.replace("/api/v1", "") + "/health"
            resp = await self._client.get(health_url, headers=self._headers())
            return resp.status_code == 200
        except Exception:
            return False

    async def store_turn(
        self,
        *,
        user_id: str,
        agent_id: str,
        agent_name: str,
        user_name: str,
        user_message: str,
        agent_reply: str,
        app_id: str,
        project_id: str,
        session_id: str,
    ) -> dict:
        """Push one agent/user turn to POST /api/v1/memory/add."""
        now_ms = int(time.time() * 1000)
        payload = {
            "session_id": session_id,
            "app_id": app_id,
            "project_id": project_id,
            "messages": [
                {
                    "sender_id": agent_id,
                    "sender_name": agent_name,
                    "role": "assistant",
                    "timestamp": now_ms,
                    "content": agent_reply,
                },
                {
                    "sender_id": user_id,
                    "sender_name": user_name,
                    "role": "user",
                    "timestamp": now_ms + 10_000,
                    "content": user_message,
                },
            ],
        }
        resp = await self._client.post(
            f"{self.base_url}/memory/add",
            json=payload,
            headers=self._headers(),
        )
        try:
            body = resp.json()
        except Exception:
            body = {"error": resp.text}
        if resp.status_code not in (200, 201):
            return {"error": body, "status_code": resp.status_code}
        return body

    async def search(
        self,
        *,
        user_id: str,
        app_id: str,
        project_id: str,
        query: str,
        top_k: int = 5,
        include_profile: bool = True,
    ) -> dict:
        """Query POST /api/v1/memory/search for a single user."""
        payload = {
            "user_id": user_id,
            "app_id": app_id,
            "project_id": project_id,
            "query": query,
            "top_k": top_k,
            "include_profile": include_profile,
        }
        resp = await self._client.post(
            f"{self.base_url}/memory/search",
            json=payload,
            headers=self._headers(),
        )
        try:
            body = resp.json()
        except Exception:
            body = {"error": resp.text}
        if resp.status_code not in (200, 201):
            return {"error": body, "status_code": resp.status_code}
        return body

    async def close(self) -> None:
        await self._client.aclose()


def load_fixture(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def extract_turns(data: dict) -> list[tuple[str, str]]:
    messages = data["messages"]
    turns: list[tuple[str, str]] = []
    for i in range(0, len(messages) - 1, 2):
        first, second = messages[i], messages[i + 1]
        if first.get("role") == "assistant" and second.get("role") == "user":
            turns.append((first["content"], second["content"]))
    return turns


def _speaker_ids(messages: list[dict]) -> tuple[str, str]:
    user_id = next(m["sender_id"] for m in messages if m.get("role") == "user")
    agent_id = next(m["sender_id"] for m in messages if m.get("role") == "assistant")
    return user_id, agent_id


def _speaker_names(
    messages: list[dict], user_id: str, agent_id: str
) -> tuple[str, str]:
    user_name = next(
        (
            m.get("sender_name", "Customer")
            for m in messages
            if m["sender_id"] == user_id
        ),
        "Customer",
    )
    agent_name = next(
        (
            m.get("sender_name", "Agent")
            for m in messages
            if m["sender_id"] == agent_id
        ),
        "Agent",
    )
    return user_name, agent_name


async def run_next_day_queries(
    client: EverOSClient,
    *,
    user_id: str,
    app_id: str,
    project_id: str,
    queries: list[str],
) -> int:
    print("\n🔍 Next-day search queries\n")
    failures = 0
    for idx, query in enumerate(queries, 1):
        result = await client.search(
            user_id=user_id,
            app_id=app_id,
            project_id=project_id,
            query=query,
            top_k=5,
        )
        ok = "error" not in result and "status_code" not in result
        status = "✅" if ok else "❌"
        print(f'{status} Q{idx:02d}: "{query}"')
        if ok:
            episodes = result.get("data", {}).get("episodes", [])
            profiles = result.get("data", {}).get("profiles", [])
            print(f"    → {len(episodes)} episodes, {len(profiles)} profiles")
            for ep in episodes[:2]:
                snippet = ep.get("episode", "")[:80].replace("\n", " ")
                print(f"       · {snippet}...")
        else:
            print(f"    → {result}")
            failures += 1
    return failures


async def run(
    base_url: str,
    api_key: str,
    fixture_path: Path,
    *,
    dry_run: bool,
    store: bool,
    search: bool,
) -> int:
    data = load_fixture(fixture_path)
    session_id = data["session_id"]
    app_id = data["app_id"]
    project_id = data["project_id"]
    messages = data["messages"]

    user_id, agent_id = _speaker_ids(messages)
    user_name, agent_name = _speaker_names(messages, user_id, agent_id)
    turns = extract_turns(data)

    print("=" * 60)
    print("Car Renewal × EverOS Memory Demo")
    print("=" * 60)
    print(f"EverOS:     {base_url}")
    print(f"Fixture:    {fixture_path}")
    print(f"Session:    {session_id}")
    print(f"App:        {app_id}")
    print(f"Project:    {project_id}")
    print(f"Speakers:   {user_name} ({user_id})  ↔  {agent_name} ({agent_id})")
    print(f"Turns:      {len(turns)}")
    print("=" * 60)

    if dry_run:
        print("\nDry-run mode — no requests will be sent.\n")
        for idx, (agent_reply, user_message) in enumerate(turns, 1):
            print(f"Turn {idx:02d}")
            print(f"  Agent: {agent_reply[:80]}...")
            print(f"  User:  {user_message[:80]}...")
        return 0

    client = EverOSClient(base_url, api_key)

    healthy = await client.health_check()
    if not healthy:
        print("\n❌ EverOS is not reachable. Check EVEROS_BASE_URL and try again.")
        await client.close()
        return 1
    print("\n✅ EverOS is healthy\n")

    failures = 0

    if store:
        for idx, (agent_reply, user_message) in enumerate(turns, 1):
            result = await client.store_turn(
                user_id=user_id,
                agent_id=agent_id,
                agent_name=agent_name,
                user_name=user_name,
                user_message=user_message,
                agent_reply=agent_reply,
                app_id=app_id,
                project_id=project_id,
                session_id=session_id,
            )
            ok = "error" not in result and "status_code" not in result
            status = "✅" if ok else "❌"
            preview = user_message[:50].replace("\n", " ")
            print(f"{status} Turn {idx:02d}: {preview}...")
            if not ok:
                print(f"   Response: {result}")
                failures += 1

        if search:
            print("\n⏳ Waiting 3s for memory indexing...")
            await asyncio.sleep(3)

    if search:
        failures += await run_next_day_queries(
            client,
            user_id=user_id,
            app_id=app_id,
            project_id=project_id,
            queries=NEXT_DAY_QUERIES,
        )

    await client.close()
    print("\n✅ Demo complete!")
    return 0 if failures == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-url",
        default=os.getenv("EVEROS_BASE_URL", "http://43.134.229.144:3389/api/v1"),
        help="EverOS API base URL",
    )
    parser.add_argument(
        "--api-key",
        default=os.getenv("EVEROS_API_KEY", ""),
        help="Optional Bearer token",
    )
    parser.add_argument(
        "--fixture",
        type=Path,
        default=Path(__file__).with_name("car_insurance_renewal_memorize.json"),
        help="Path to the memorize-format JSON fixture",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print turns without sending requests",
    )
    parser.add_argument(
        "--search",
        action="store_true",
        help="After storing turns, run next-day search queries",
    )
    parser.add_argument(
        "--search-only",
        action="store_true",
        help="Skip storing turns and only run next-day search queries",
    )
    args = parser.parse_args()

    store = not args.search_only
    search = args.search or args.search_only

    return asyncio.run(
        run(
            args.base_url,
            args.api_key,
            args.fixture,
            dry_run=args.dry_run,
            store=store,
            search=search,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
