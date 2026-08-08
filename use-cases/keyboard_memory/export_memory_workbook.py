#!/usr/bin/env python3
"""Export keyboard-memory source conversation and timelines to XLSX."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

DEFAULT_SOURCE = Path(__file__).with_name("source_conversation.json")
DEFAULT_QUESTIONS = Path(__file__).with_name(
    "retrieval_questions_sunshuai_xiaomei.json"
)
DEFAULT_OUTPUT = Path(__file__).with_name("outputs") / "keyboard_memory_timeline.xlsx"
DEFAULT_BASE_URL = os.environ.get("EVEROS_BASE_URL", "http://127.0.0.1:8000/api/v1")
DISPLAY_TZ = ZoneInfo("Asia/Shanghai")


async def fetch_episodes(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    user_id: str,
    app_id: str,
    project_id: str,
    page_size: int,
) -> list[dict[str, Any]]:
    """Fetch all episode rows for one user, sorted by timestamp asc."""

    url = f"{base_url.rstrip('/')}/memory/get"
    episodes: list[dict[str, Any]] = []
    page = 1

    while True:
        payload = {
            "user_id": user_id,
            "app_id": app_id,
            "project_id": project_id,
            "memory_type": "episode",
            "page": page,
            "page_size": page_size,
            "sort_by": "timestamp",
            "sort_order": "asc",
        }
        response = await client.post(url, json=payload)
        response.raise_for_status()
        data = response.json()["data"]
        page_episodes = data.get("episodes", [])
        episodes.extend(page_episodes)

        if len(episodes) >= int(data.get("total_count", len(episodes))):
            break
        if not page_episodes:
            break
        page += 1

    return episodes


async def fetch_profile(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    user_id: str,
    app_id: str,
    project_id: str,
) -> dict[str, Any]:
    """Fetch the first profile row for one user."""

    url = f"{base_url.rstrip('/')}/memory/get"
    payload = {
        "user_id": user_id,
        "app_id": app_id,
        "project_id": project_id,
        "memory_type": "profile",
    }
    response = await client.post(url, json=payload)
    response.raise_for_status()
    profiles = response.json().get("data", {}).get("profiles", [])
    return profiles[0] if profiles else {}


async def search_customer_atomic_facts(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    customer_id: str,
    app_id: str,
    project_id: str,
    questions: list[dict[str, Any]],
    top_k: int,
    method: str,
) -> list[dict[str, Any]]:
    """Search customer-owned user episodes and collect nested atomic facts."""

    url = f"{base_url.rstrip('/')}/memory/search"
    rows: list[dict[str, Any]] = []
    for question in questions:
        query = str(question.get("query", "")).strip()
        if not query:
            continue
        payload = {
            "user_id": customer_id,
            "app_id": app_id,
            "project_id": project_id,
            "query": query,
            "method": method,
            "top_k": top_k,
        }
        response = await client.post(url, json=payload)
        response.raise_for_status()
        episodes = response.json().get("data", {}).get("episodes", [])
        rows.append(
            {
                "question": query,
                "atomic_facts": _format_atomic_facts(
                    episodes,
                    keywords=question.get("expected_keywords"),
                ),
            }
        )
    return rows


def write_workbook(
    *,
    source: dict[str, Any],
    agent_episodes: list[dict[str, Any]],
    customer_episodes: list[dict[str, Any]],
    customer_profile: dict[str, Any],
    customer_retrieval_rows: list[dict[str, Any]],
    output: Path,
) -> None:
    wb = Workbook()
    raw_ws = wb.active
    raw_ws.title = "原始对话"

    _write_rows(
        raw_ws,
        ["role", "sender_name", "timestamp", "content"],
        [
            [
                msg.get("role", ""),
                msg.get("sender_name", ""),
                format_epoch_ms(msg.get("timestamp")),
                msg.get("content", ""),
            ]
            for msg in source["messages"]
        ],
    )

    agent_name = source.get("agent_name") or "代理人"
    customer_name = source.get("customer_name") or "客户"
    _write_timeline_sheet(
        wb.create_sheet(f"{agent_name}时间线(代理人)"),
        agent_episodes,
    )
    _write_timeline_sheet(
        wb.create_sheet(f"{customer_name}时间线(客户)"),
        customer_episodes,
    )
    _write_agent_retrieval_sheet(
        wb.create_sheet("代理人召回验证"),
        agent_name=agent_name,
        rows=customer_retrieval_rows,
    )
    _write_customer_profile_sheet(
        wb.create_sheet(f"{customer_name}画像(客户)"),
        profile=customer_profile,
    )

    for ws in wb.worksheets:
        _style_sheet(ws)

    output.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output)


def _write_timeline_sheet(ws: Any, episodes: list[dict[str, Any]]) -> None:
    _write_rows(
        ws,
        ["时间戳", "主题", "片段总结", "片段"],
        [
            [
                format_iso_datetime(ep.get("timestamp")),
                ep.get("subject", ""),
                ep.get("summary", ""),
                ep.get("episode", ""),
            ]
            for ep in episodes
        ],
    )


def _write_agent_retrieval_sheet(
    ws: Any,
    *,
    agent_name: str,
    rows: list[dict[str, Any]],
) -> None:
    _write_rows(
        ws,
        ["代理人名称", "问题", "召回记忆"],
        [
            [
                agent_name,
                row.get("question", ""),
                row.get("atomic_facts", ""),
            ]
            for row in rows
        ],
    )


def _write_customer_profile_sheet(ws: Any, *, profile: dict[str, Any]) -> None:
    profile_data = profile.get("profile_data", {})
    if not isinstance(profile_data, dict):
        profile_data = {}
    _write_rows(
        ws,
        ["画像总结", "显性画像", "隐性画像"],
        [
            [
                profile_data.get("summary", ""),
                _format_explicit_info(profile_data.get("explicit_info")),
                _format_implicit_traits(profile_data.get("implicit_traits")),
            ]
        ],
    )


def _format_explicit_info(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    lines: list[str] = []
    for item in value:
        if isinstance(item, dict):
            category = str(item.get("category", "")).strip()
            description = str(item.get("description", "")).strip()
            if category or description:
                lines.append(f"{category}：{description}")
        elif item:
            lines.append(str(item))
    return "\n".join(lines)


def _format_implicit_traits(value: Any) -> str:
    if not isinstance(value, list):
        return ""
    lines: list[str] = []
    for item in value:
        if isinstance(item, dict):
            trait = str(item.get("trait", "")).strip()
            basis = str(item.get("basis", "")).strip()
            if trait or basis:
                lines.append(f"{trait}：{basis}")
        elif item:
            lines.append(str(item))
    return "\n".join(lines)


def _format_atomic_facts(
    episodes: list[dict[str, Any]],
    *,
    keywords: Any = None,
) -> str:
    keyword_list = _normalize_keywords(keywords)
    facts: list[str] = []
    seen: set[str] = set()
    for episode in episodes:
        for fact in episode.get("atomic_facts", []) or []:
            content = str(fact.get("content", "")).strip()
            if not content or content in seen:
                continue
            if keyword_list and not _matches_any_keyword(content, keyword_list):
                continue
            seen.add(content)
            facts.append(content)
    return "\n".join(f"{idx}. {fact}" for idx, fact in enumerate(facts, start=1))


def _normalize_keywords(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip().lower() for item in value if str(item).strip()]


def _matches_any_keyword(text: str, keywords: list[str]) -> bool:
    normalized = text.lower()
    return any(keyword in normalized for keyword in keywords)


def _write_rows(ws: Any, headers: list[str], rows: list[list[Any]]) -> None:
    ws.append(headers)
    for row in rows:
        ws.append(row)


def _style_sheet(ws: Any) -> None:
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    ws.freeze_panes = "A2"
    widths = {
        "role": 14,
        "sender_name": 18,
        "timestamp": 22,
        "content": 80,
        "时间戳": 22,
        "主题": 36,
        "片段总结": 60,
        "片段": 100,
        "代理人名称": 18,
        "问题": 56,
        "召回记忆": 100,
        "画像总结": 60,
        "显性画像": 100,
        "隐性画像": 100,
    }
    for col_idx, cell in enumerate(ws[1], start=1):
        width = widths.get(str(cell.value), 24)
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)


def format_epoch_ms(value: Any) -> str:
    if value is None or value == "":
        return ""
    timestamp_ms = int(value)
    return (
        datetime.fromtimestamp(timestamp_ms / 1000, tz=UTC)
        .astimezone(DISPLAY_TZ)
        .strftime("%Y-%m-%d %H:%M:%S")
    )


def format_iso_datetime(value: Any) -> str:
    if not value:
        return ""
    text = str(value)
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    return (
        datetime.fromisoformat(text)
        .astimezone(DISPLAY_TZ)
        .strftime("%Y-%m-%d %H:%M:%S")
    )


async def run(args: argparse.Namespace) -> None:
    source = json.loads(args.source.read_text(encoding="utf-8"))
    agent_id = args.agent_user_id or source["agent_id"]
    customer_id = args.customer_user_id or source["customer_id"]
    questions_data = load_questions_data(args.questions)
    search_customer_id = args.search_user_id or questions_data.get(
        "customer_user_id", customer_id
    )
    questions = filter_questions(questions_data["questions"], owner_type="customer")

    async with httpx.AsyncClient(
        timeout=args.timeout,
        trust_env=args.trust_env,
    ) as client:
        (
            agent_episodes,
            customer_episodes,
            customer_profile,
            customer_retrieval_rows,
        ) = await asyncio.gather(
            fetch_episodes(
                client,
                base_url=args.base_url,
                user_id=agent_id,
                app_id=source["app_id"],
                project_id=source["project_id"],
                page_size=args.page_size,
            ),
            fetch_episodes(
                client,
                base_url=args.base_url,
                user_id=customer_id,
                app_id=source["app_id"],
                project_id=source["project_id"],
                page_size=args.page_size,
            ),
            fetch_profile(
                client,
                base_url=args.base_url,
                user_id=customer_id,
                app_id=source["app_id"],
                project_id=source["project_id"],
            ),
            search_customer_atomic_facts(
                client,
                base_url=args.base_url,
                customer_id=search_customer_id,
                app_id=source["app_id"],
                project_id=source["project_id"],
                questions=questions,
                top_k=args.search_top_k,
                method=args.search_method,
            ),
        )

    write_workbook(
        source=source,
        agent_episodes=agent_episodes,
        customer_episodes=customer_episodes,
        customer_profile=customer_profile,
        customer_retrieval_rows=customer_retrieval_rows,
        output=args.output,
    )
    print(f"wrote {args.output}")
    print(f"agent episodes: {len(agent_episodes)}")
    print(f"customer episodes: {len(customer_episodes)}")
    print(f"customer profile: {'yes' if customer_profile else 'no'}")
    print(f"search user_id: {search_customer_id}")
    print(f"customer retrieval questions: {len(customer_retrieval_rows)}")


def load_questions_data(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {"questions": [], "customer_user_id": None}
    data = json.loads(path.read_text(encoding="utf-8"))
    questions = data.get("questions", [])
    if not isinstance(questions, list):
        raise ValueError(f"questions must be a list: {path}")
    customer = data.get("customer", {})
    customer_user_id = (
        customer.get("user_id") if isinstance(customer, dict) else None
    )
    return {"questions": questions, "customer_user_id": customer_user_id}


def filter_questions(
    questions: list[dict[str, Any]],
    *,
    owner_type: str,
) -> list[dict[str, Any]]:
    return [
        question
        for question in questions
        if isinstance(question, dict) and question.get("owner_type") == owner_type
    ]


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Export keyboard-memory conversation, /memory/get timelines, "
            "and /memory/search recall checks to xlsx."
        )
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--agent-user-id", default=None)
    parser.add_argument("--customer-user-id", default=None)
    parser.add_argument(
        "--search-user-id",
        default=None,
        help=(
            "Override the user_id used for /memory/search recall checks. "
            "Defaults to questions.customer.user_id, then source.customer_id."
        ),
    )
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--search-top-k", type=int, default=5)
    parser.add_argument(
        "--search-method",
        choices=["keyword", "vector", "hybrid", "agentic"],
        default="hybrid",
    )
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument(
        "--trust-env",
        action="store_true",
        help="Use HTTP_PROXY/HTTPS_PROXY/NO_PROXY from the environment.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    asyncio.run(run(parse_args(argv or sys.argv[1:])))


if __name__ == "__main__":
    main()
