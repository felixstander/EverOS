#!/usr/bin/env python3
"""Benchmark EverOS /memory/add and /memory/search for insurance memories."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import statistics
import sys
import time
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


HERE = Path(__file__).resolve().parent
DEFAULT_SOURCE = HERE / "source_conversations_multi_customer.json"
DEFAULT_OUT_DIR = HERE / "out"
DEFAULT_BASE_URL = "http://127.0.0.1:8000/api/v1"

Endpoint = Literal["add", "flush", "search"]

REQUEST_FIELD_LABELS = {
    "endpoint": "接口",
    "label": "请求标签",
    "request_id": "请求ID",
    "customer_id": "客户ID",
    "customer_name": "客户姓名",
    "query": "搜索问题",
    "status_code": "HTTP状态码",
    "ok": "是否成功",
    "latency_ms": "HTTP耗时ms",
    "response_count": "响应条数",
    "result_status": "接口返回状态",
    "error": "错误信息",
    "started_at": "开始时间",
    "ended_at": "结束时间",
    "payload_chars": "请求体字符数",
}

STAGE_FIELD_LABELS = {
    "request_id": "请求ID",
    "event": "日志事件",
    "category": "阶段分类",
    "duration_ms": "阶段耗时ms",
    "success": "是否成功",
    "endpoint_hint": "推断接口",
    "owner_id": "Owner ID",
    "session_id": "会话ID",
    "table": "表名",
    "raw": "原始日志",
}

SUMMARY_LABELS = {
    "generated_at": "生成时间",
    "base_url": "API地址",
    "source": "数据集文件",
    "session_mode": "会话模式",
    "owner_mode": "记忆Owner模式",
    "search_method": "搜索方法",
    "add_concurrency": "add并发数",
    "search_concurrency": "search并发数",
    "log_file": "服务端日志文件",
    "parsed_stage_event_count": "解析到的链路事件数",
}

ENDPOINT_LABELS = {
    "add": "记忆新增",
    "flush": "记忆落盘",
    "search": "记忆搜索",
}

STATS_LABELS = {
    "request_count": "请求数",
    "success_count": "成功数",
    "avg": "平均耗时ms",
    "p50": "P50耗时ms",
    "p95": "P95耗时ms",
    "max": "最大耗时ms",
    "min": "最小耗时ms",
}

STAGE_CATEGORY_LABELS = {
    "api_add": "接口-记忆新增",
    "api_flush": "接口-记忆落盘",
    "api_search": "接口-记忆搜索",
    "llm": "LLM",
    "embedding": "Embedding",
    "rerank": "重排",
    "boundary": "Boundary检测",
    "episode_extract": "Episode抽取",
    "write_markdown": "写Markdown",
    "read_markdown": "读Markdown",
    "build_index_row": "构建索引行",
    "write_index": "写入索引",
    "read_index": "读取索引",
    "read_vector_db": "读取向量库",
    "read_database": "读取数据库",
    "search_pipeline": "搜索流程",
    "recall_pipeline": "召回流程",
    "cascade": "Cascade处理",
    "other": "其他",
}


@dataclass
class RequestRecord:
    endpoint: Endpoint
    label: str
    request_id: str | None
    customer_id: str | None
    customer_name: str | None
    query: str | None
    status_code: int | None
    ok: bool
    latency_ms: float
    response_count: int | None
    result_status: str | None
    error: str | None
    started_at: str
    ended_at: str
    payload_chars: int


@dataclass
class StageEvent:
    request_id: str | None
    event: str
    category: str
    duration_ms: float
    success: bool | None
    endpoint_hint: str | None
    owner_id: str | None
    session_id: str | None
    table: str | None
    raw: str


def load_source(path: Path) -> dict[str, Any]:
    source = json.loads(path.read_text(encoding="utf-8"))
    required = [
        "session_id",
        "app_id",
        "project_id",
        "agent_id",
        "agent_name",
        "assistant_id",
        "assistant_name",
        "conversations",
    ]
    missing = [key for key in required if key not in source]
    if missing:
        raise ValueError(f"source json missing field(s): {missing}")
    if not isinstance(source["conversations"], list) or not source["conversations"]:
        raise ValueError("source json field 'conversations' must be a non-empty list")
    return source


def build_add_payloads(
    source: dict[str, Any],
    *,
    session_mode: Literal["shared", "per_customer"],
    owner_mode: Literal["customer", "agent"],
) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for conv in source["conversations"]:
        customer_id = conv["customer_id"]
        customer_name = conv["customer_name"]
        session_id = source["session_id"]
        if session_mode == "per_customer":
            session_id = f"{source['session_id']}_{customer_id}"

        for round_index, messages in enumerate(
            split_rounds(conv["messages"]),
            start=1,
        ):
            payload_messages = [
                to_api_message(
                    msg,
                    source=source,
                    customer_id=customer_id,
                    customer_name=customer_name,
                    owner_mode=owner_mode,
                )
                for msg in messages
            ]
            payloads.append(
                {
                    "label": f"{customer_id}_round_{round_index:02d}",
                    "customer_id": customer_id,
                    "customer_name": customer_name,
                    "payload": {
                        "session_id": session_id,
                        "app_id": source["app_id"],
                        "project_id": source["project_id"],
                        "messages": payload_messages,
                    },
                }
            )
    return payloads


def split_rounds(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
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
            raise ValueError("conversation messages must start with a user turn")
    if current:
        rounds.append(current)
    return rounds


def to_api_message(
    msg: dict[str, Any],
    *,
    source: dict[str, Any],
    customer_id: str,
    customer_name: str,
    owner_mode: Literal["customer", "agent"],
) -> dict[str, Any]:
    if msg["role"] == "assistant":
        return {
            "sender_id": source["assistant_id"],
            "sender_name": source["assistant_name"],
            "role": "assistant",
            "timestamp": msg["timestamp"],
            "content": msg["content"],
        }

    if owner_mode == "agent":
        sender_id = source["agent_id"]
        sender_name = source["agent_name"]
    else:
        sender_id = customer_id
        sender_name = customer_name
    return {
        "sender_id": sender_id,
        "sender_name": sender_name,
        "role": "user",
        "timestamp": msg["timestamp"],
        "content": msg["content"],
    }


def build_search_payloads(
    source: dict[str, Any],
    *,
    owner_mode: Literal["customer", "agent"],
    method: str,
    top_k: int,
    include_profile: bool,
) -> list[dict[str, Any]]:
    payloads: list[dict[str, Any]] = []
    for conv in source["conversations"]:
        customer_id = conv["customer_id"]
        customer_name = conv["customer_name"]
        for query_index, recall in enumerate(conv.get("recall_queries", []), start=1):
            payload: dict[str, Any] = {
                "app_id": source["app_id"],
                "project_id": source["project_id"],
                "query": recall["query"],
                "method": method,
                "top_k": top_k,
                "include_profile": include_profile,
            }
            if owner_mode == "agent":
                payload["agent_id"] = source["agent_id"]
            else:
                payload["user_id"] = customer_id
            payloads.append(
                {
                    "label": f"{customer_id}_query_{query_index:02d}",
                    "customer_id": customer_id,
                    "customer_name": customer_name,
                    "query": recall["query"],
                    "expected_terms": recall.get("expected_terms", []),
                    "payload": payload,
                }
            )
    return payloads


async def post_json(
    client: httpx.AsyncClient,
    url: str,
    payload: dict[str, Any],
    *,
    endpoint: Endpoint,
    label: str,
    customer_id: str | None = None,
    customer_name: str | None = None,
    query: str | None = None,
) -> RequestRecord:
    started = datetime.now(UTC)
    start = time.perf_counter()
    status_code: int | None = None
    request_id: str | None = None
    response_count: int | None = None
    result_status: str | None = None
    error: str | None = None
    ok = False

    try:
        response = await client.post(url, json=payload)
        status_code = response.status_code
        try:
            body: Any = response.json()
        except json.JSONDecodeError:
            body = response.text
        if isinstance(body, dict):
            request_id = body.get("request_id")
            response_count = response_item_count(endpoint, body)
            result_status = response_status(body)
        response.raise_for_status()
        ok = True
    except Exception as exc:  # noqa: BLE001 - records benchmark failures.
        error = repr(exc)

    ended = datetime.now(UTC)
    payload_chars = len(json.dumps(payload, ensure_ascii=False))
    return RequestRecord(
        endpoint=endpoint,
        label=label,
        request_id=request_id,
        customer_id=customer_id,
        customer_name=customer_name,
        query=query,
        status_code=status_code,
        ok=ok,
        latency_ms=(time.perf_counter() - start) * 1000,
        response_count=response_count,
        result_status=result_status,
        error=error,
        started_at=started.isoformat(),
        ended_at=ended.isoformat(),
        payload_chars=payload_chars,
    )


def response_item_count(endpoint: Endpoint, body: dict[str, Any]) -> int | None:
    data = body.get("data")
    if not isinstance(data, dict):
        return None
    if endpoint == "add":
        return data.get("message_count")
    if endpoint == "flush":
        return None
    if endpoint == "search":
        total = 0
        for key in (
            "episodes",
            "profiles",
            "agent_cases",
            "agent_skills",
            "unprocessed_messages",
        ):
            value = data.get(key)
            if isinstance(value, list):
                total += len(value)
        return total
    return None


def response_status(body: dict[str, Any]) -> str | None:
    data = body.get("data")
    if isinstance(data, dict):
        status = data.get("status")
        return str(status) if status is not None else None
    return None


async def run_many(
    client: httpx.AsyncClient,
    items: list[dict[str, Any]],
    *,
    url: str,
    endpoint: Endpoint,
    concurrency: int,
) -> list[RequestRecord]:
    semaphore = asyncio.Semaphore(concurrency)

    async def one(item: dict[str, Any]) -> RequestRecord:
        async with semaphore:
            return await post_json(
                client,
                url,
                item["payload"],
                endpoint=endpoint,
                label=item["label"],
                customer_id=item.get("customer_id"),
                customer_name=item.get("customer_name"),
                query=item.get("query"),
            )

    tasks = [asyncio.create_task(one(item)) for item in items]
    results: list[RequestRecord] = []
    for coro in asyncio.as_completed(tasks):
        result = await coro
        print(
            f"{result.endpoint:6s} {result.label:34s} "
            f"{result.status_code} {result.latency_ms:9.1f} ms"
        )
        results.append(result)
    return results


async def run_benchmark(args: argparse.Namespace) -> None:
    source = load_source(args.source)
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    add_items = build_add_payloads(
        source,
        session_mode=args.session_mode,
        owner_mode=args.owner_mode,
    )
    search_items = build_search_payloads(
        source,
        owner_mode=args.owner_mode,
        method=args.search_method,
        top_k=args.top_k,
        include_profile=args.include_profile,
    )
    if args.limit_customers > 0:
        allowed = {
            conv["customer_id"]
            for conv in source["conversations"][: args.limit_customers]
        }
        add_items = [item for item in add_items if item["customer_id"] in allowed]
        search_items = [item for item in search_items if item["customer_id"] in allowed]

    print(
        f"Prepared {len(add_items)} add requests and {len(search_items)} "
        f"search requests; add concurrency={args.add_concurrency}, "
        f"search concurrency={args.search_concurrency}."
    )

    records: list[RequestRecord] = []
    timeout = httpx.Timeout(args.timeout)
    async with httpx.AsyncClient(timeout=timeout, trust_env=args.trust_env) as client:
        if not args.skip_add:
            add_url = f"{args.base_url.rstrip('/')}/memory/add"
            records.extend(
                await run_many(
                    client,
                    add_items,
                    url=add_url,
                    endpoint="add",
                    concurrency=args.add_concurrency,
                )
            )

        if args.flush and not args.skip_add:
            flush_url = f"{args.base_url.rstrip('/')}/memory/flush"
            flush_payloads = build_flush_payloads(source, args.session_mode, add_items)
            records.extend(
                await run_many(
                    client,
                    flush_payloads,
                    url=flush_url,
                    endpoint="flush",
                    concurrency=args.flush_concurrency,
                )
            )

        if args.settle_seconds > 0:
            print(f"Waiting {args.settle_seconds:.1f}s for cascade/index workers...")
            await asyncio.sleep(args.settle_seconds)

        if not args.skip_search:
            search_url = f"{args.base_url.rstrip('/')}/memory/search"
            records.extend(
                await run_many(
                    client,
                    search_items,
                    url=search_url,
                    endpoint="search",
                    concurrency=args.search_concurrency,
                )
            )

    jsonl_path = out_dir / "requests.jsonl"
    write_jsonl(jsonl_path, records)

    stage_events = parse_log_file(args.log_file) if args.log_file else []
    xlsx_path = args.output or out_dir / "insurance_memory_loadtest.xlsx"
    write_excel(
        xlsx_path,
        records=records,
        stage_events=stage_events,
        recall_items=search_items,
        args=args,
    )
    print(f"Wrote {jsonl_path}")
    print(f"Wrote {xlsx_path}")


def build_flush_payloads(
    source: dict[str, Any],
    session_mode: Literal["shared", "per_customer"],
    add_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    session_ids: dict[str, tuple[str | None, str | None]] = {}
    if session_mode == "shared":
        session_ids[source["session_id"]] = (None, None)
    else:
        for item in add_items:
            session_id = item["payload"]["session_id"]
            session_ids[session_id] = (
                item.get("customer_id"),
                item.get("customer_name"),
            )
    return [
        {
            "label": f"flush_{session_id}",
            "customer_id": customer_id,
            "customer_name": customer_name,
            "payload": {
                "session_id": session_id,
                "app_id": source["app_id"],
                "project_id": source["project_id"],
            },
        }
        for session_id, (customer_id, customer_name) in session_ids.items()
    ]


def write_jsonl(path: Path, records: list[RequestRecord]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")


JSON_LINE_RE = re.compile(r"^\s*\{.*\}\s*$")
EVENT_RE = re.compile(r"(【[^】]+】)")
KV_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=('[^']*'|\"[^\"]*\"|[^ ]+)")


def parse_log_file(path: Path | None) -> list[StageEvent]:
    if path is None or not path.exists():
        return []
    events: list[StageEvent] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        event = parse_log_line(line)
        if event is not None:
            events.append(event)
    return events


def parse_log_line(line: str) -> StageEvent | None:
    data: dict[str, Any] | None = None
    if JSON_LINE_RE.match(line):
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            data = parsed

    if data is not None:
        event_name = str(data.get("event", ""))
        duration = parse_float(data.get("duration_ms"))
        if "耗时" not in event_name or duration is None:
            return None
        return StageEvent(
            request_id=none_if_empty(data.get("request_id")),
            event=event_name,
            category=stage_category(event_name, data),
            duration_ms=duration,
            success=parse_bool(data.get("success")),
            endpoint_hint=endpoint_hint(event_name),
            owner_id=none_if_empty(
                data.get("owner_id") or data.get("context_owner_id")
            ),
            session_id=none_if_empty(
                data.get("session_id") or data.get("context_session_id")
            ),
            table=none_if_empty(data.get("table")),
            raw=line,
        )

    match = EVENT_RE.search(line)
    if not match:
        return None
    event_name = match.group(1)
    fields = parse_text_kvs(line)
    duration = parse_float(fields.get("duration_ms"))
    if duration is None:
        return None
    return StageEvent(
        request_id=none_if_empty(fields.get("request_id")),
        event=event_name,
        category=stage_category(event_name, fields),
        duration_ms=duration,
        success=parse_bool(fields.get("success")),
        endpoint_hint=endpoint_hint(event_name),
        owner_id=none_if_empty(
            fields.get("owner_id") or fields.get("context_owner_id")
        ),
        session_id=none_if_empty(
            fields.get("session_id") or fields.get("context_session_id")
        ),
        table=none_if_empty(fields.get("table")),
        raw=line,
    )


def parse_text_kvs(line: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for key, raw_value in KV_RE.findall(line):
        value = raw_value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        fields[key] = value
    return fields


def stage_category(event: str, fields: dict[str, Any]) -> str:
    table = str(fields.get("table") or "")
    if "模型耗时-LLM" in event:
        return "llm"
    if "模型耗时-Embedding" in event:
        return "embedding"
    if "模型耗时-Rerank" in event:
        return "rerank"
    if "接口耗时-记忆新增" in event:
        return "api_add"
    if "接口耗时-记忆搜索" in event:
        return "api_search"
    if "接口耗时-记忆落盘" in event:
        return "api_flush"
    if "Boundary检测" in event:
        return "boundary"
    if "Episode抽取" in event:
        return "episode_extract"
    if "Markdown耗时" in event:
        if "解析" in event:
            return "read_markdown"
        return "write_markdown"
    if "Cascade耗时-构建索引行" in event:
        return "build_index_row"
    if "Cascade耗时" in event:
        return "cascade"
    if "搜索耗时-用户画像" in event or "搜索耗时-未处理消息" in event:
        return "read_database"
    if "搜索耗时" in event:
        return "search_pipeline"
    if "召回耗时" in event:
        return "recall_pipeline"
    if "LanceDB耗时" in event:
        if any(word in event for word in ("新增", "Upsert", "写入", "更新", "删除")):
            return "write_index"
        if table:
            return "read_vector_db"
        return "read_index"
    return "other"


def endpoint_hint(event: str) -> str | None:
    if "记忆新增" in event or "Boundary" in event or "Episode抽取" in event:
        return "add"
    if "记忆搜索" in event or "搜索耗时" in event or "召回耗时" in event:
        return "search"
    if "记忆落盘" in event:
        return "flush"
    return None


def none_if_empty(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    return None if text in {"", "None", "null"} else text


def parse_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).lower()
    if text == "true":
        return True
    if text == "false":
        return False
    return None


def write_excel(
    path: Path,
    *,
    records: list[RequestRecord],
    stage_events: list[StageEvent],
    recall_items: list[dict[str, Any]],
    args: argparse.Namespace,
) -> None:
    wb = Workbook()
    default = wb.active
    default.title = "summary"
    write_summary(default, records, stage_events, args)
    write_requests_sheet(wb.create_sheet("requests"), records)
    write_add_status_sheet(wb.create_sheet("add_status"), records)
    write_request_stages_sheet(wb.create_sheet("request_stages"), records, stage_events)
    write_stage_summary_sheet(wb.create_sheet("stage_summary"), stage_events)
    write_stage_events_sheet(wb.create_sheet("stage_events"), stage_events)
    write_recall_sheet(wb.create_sheet("recall_dataset"), recall_items)
    write_errors_sheet(wb.create_sheet("errors"), records)
    for ws in wb.worksheets:
        style_sheet(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def write_summary(
    ws: Any,
    records: list[RequestRecord],
    stage_events: list[StageEvent],
    args: argparse.Namespace,
) -> None:
    ws.append(["指标", "值"])
    ws.append([SUMMARY_LABELS["generated_at"], datetime.now(UTC).isoformat()])
    ws.append([SUMMARY_LABELS["base_url"], args.base_url])
    ws.append([SUMMARY_LABELS["source"], str(args.source)])
    ws.append([SUMMARY_LABELS["session_mode"], args.session_mode])
    ws.append([SUMMARY_LABELS["owner_mode"], args.owner_mode])
    ws.append([SUMMARY_LABELS["search_method"], args.search_method])
    ws.append([SUMMARY_LABELS["add_concurrency"], args.add_concurrency])
    ws.append([SUMMARY_LABELS["search_concurrency"], args.search_concurrency])
    ws.append([SUMMARY_LABELS["log_file"], str(args.log_file) if args.log_file else ""])
    ws.append([SUMMARY_LABELS["parsed_stage_event_count"], len(stage_events)])

    for endpoint in ("add", "flush", "search"):
        endpoint_records = [r for r in records if r.endpoint == endpoint]
        stats = latency_stats([r.latency_ms for r in endpoint_records])
        endpoint_label = ENDPOINT_LABELS[endpoint]
        ws.append([f"{endpoint_label}-{STATS_LABELS['request_count']}", len(endpoint_records)])
        ws.append(
            [
                f"{endpoint_label}-{STATS_LABELS['success_count']}",
                sum(1 for r in endpoint_records if r.ok),
            ]
        )
        for key, value in stats.items():
            ws.append([f"{endpoint_label}-{STATS_LABELS[key]}", value])

    ws.append([])
    ws.append(["阶段分类", "事件数", "平均耗时ms", "P50耗时ms", "P95耗时ms", "最大耗时ms"])
    for category, events in sorted(group_stage_events(stage_events).items()):
        stats = latency_stats([e.duration_ms for e in events])
        ws.append(
            [
                STAGE_CATEGORY_LABELS.get(category, category),
                len(events),
                stats["avg"],
                stats["p50"],
                stats["p95"],
                stats["max"],
            ]
        )


def write_requests_sheet(ws: Any, records: list[RequestRecord]) -> None:
    field_names = (
        list(asdict(records[0]).keys())
        if records
        else list(RequestRecord.__annotations__)
    )
    ws.append([REQUEST_FIELD_LABELS.get(field, field) for field in field_names])
    for record in records:
        row = asdict(record)
        ws.append([row.get(field) for field in field_names])


def write_add_status_sheet(ws: Any, records: list[RequestRecord]) -> None:
    ws.append(
        [
            "请求标签",
            "客户ID",
            "客户姓名",
            "请求ID",
            "HTTP状态码",
            "HTTP耗时ms",
            "接口返回状态",
            "本轮消息数",
            "是否成功",
            "错误信息",
        ]
    )
    for record in records:
        if record.endpoint != "add":
            continue
        ws.append(
            [
                record.label,
                record.customer_id,
                record.customer_name,
                record.request_id,
                record.status_code,
                round(record.latency_ms, 3),
                record.result_status,
                record.response_count,
                record.ok,
                record.error,
            ]
        )


def write_stage_summary_sheet(ws: Any, events: list[StageEvent]) -> None:
    ws.append(
        [
            "阶段分类",
            "阶段分类代码",
            "日志事件",
            "事件数",
            "平均耗时ms",
            "P50耗时ms",
            "P95耗时ms",
            "最大耗时ms",
        ]
    )
    grouped: dict[tuple[str, str], list[StageEvent]] = defaultdict(list)
    for event in events:
        grouped[(event.category, event.event)].append(event)
    for (category, event_name), items in sorted(grouped.items()):
        stats = latency_stats([item.duration_ms for item in items])
        ws.append(
            [
                STAGE_CATEGORY_LABELS.get(category, category),
                category,
                event_name,
                len(items),
                stats["avg"],
                stats["p50"],
                stats["p95"],
                stats["max"],
            ]
        )


def write_request_stages_sheet(
    ws: Any,
    records: list[RequestRecord],
    events: list[StageEvent],
) -> None:
    categories = [
        "api_add",
        "api_flush",
        "api_search",
        "llm",
        "embedding",
        "rerank",
        "boundary",
        "episode_extract",
        "write_markdown",
        "read_markdown",
        "build_index_row",
        "write_index",
        "read_index",
        "read_vector_db",
        "read_database",
        "search_pipeline",
        "recall_pipeline",
        "cascade",
    ]
    events_by_request: dict[str, list[StageEvent]] = defaultdict(list)
    for event in events:
        if event.request_id:
            events_by_request[event.request_id].append(event)

    headers = [
        "接口",
        "请求标签",
        "请求ID",
        "客户ID",
        "HTTP耗时ms",
        *[
            f"{STAGE_CATEGORY_LABELS.get(category, category)}耗时合计ms"
            for category in categories
        ],
        *[
            f"{STAGE_CATEGORY_LABELS.get(category, category)}事件数"
            for category in categories
        ],
    ]
    ws.append(headers)
    for record in records:
        by_category: dict[str, list[float]] = defaultdict(list)
        if record.request_id:
            for event in events_by_request.get(record.request_id, []):
                by_category[event.category].append(event.duration_ms)
        ws.append(
            [
                record.endpoint,
                record.label,
                record.request_id,
                record.customer_id,
                round(record.latency_ms, 3),
                *[
                    (
                        round(sum(by_category.get(category, [])), 3)
                        if by_category.get(category)
                        else None
                    )
                    for category in categories
                ],
                *[len(by_category.get(category, [])) for category in categories],
            ]
        )


def write_stage_events_sheet(ws: Any, events: list[StageEvent]) -> None:
    field_names = list(StageEvent.__annotations__)
    ws.append([STAGE_FIELD_LABELS.get(field, field) for field in field_names])
    for event in events:
        row = asdict(event)
        ws.append([row.get(field) for field in field_names])


def write_recall_sheet(ws: Any, recall_items: list[dict[str, Any]]) -> None:
    ws.append(["请求标签", "客户ID", "客户姓名", "搜索问题", "期望命中关键词"])
    for item in recall_items:
        ws.append(
            [
                item["label"],
                item["customer_id"],
                item["customer_name"],
                item["query"],
                ", ".join(item.get("expected_terms", [])),
            ]
        )


def write_errors_sheet(ws: Any, records: list[RequestRecord]) -> None:
    ws.append(["接口", "请求标签", "HTTP状态码", "HTTP耗时ms", "错误信息"])
    for record in records:
        if not record.ok or record.error:
            ws.append(
                [
                    record.endpoint,
                    record.label,
                    record.status_code,
                    record.latency_ms,
                    record.error,
                ]
            )


def group_stage_events(events: list[StageEvent]) -> dict[str, list[StageEvent]]:
    grouped: dict[str, list[StageEvent]] = defaultdict(list)
    for event in events:
        grouped[event.category].append(event)
    return grouped


def latency_stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"avg": None, "p50": None, "p95": None, "max": None, "min": None}
    ordered = sorted(values)
    return {
        "avg": round(statistics.fmean(ordered), 3),
        "p50": round(percentile(ordered, 0.50), 3),
        "p95": round(percentile(ordered, 0.95), 3),
        "max": round(max(ordered), 3),
        "min": round(min(ordered), 3),
    }


def percentile(ordered: list[float], q: float) -> float:
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    lower = math.floor(pos)
    upper = math.ceil(pos)
    if lower == upper:
        return ordered[lower]
    weight = pos - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def style_sheet(ws: Any) -> None:
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="top")
    for row in ws.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for column_cells in ws.columns:
        max_len = 8
        column = get_column_letter(column_cells[0].column)
        for cell in column_cells[:100]:
            value = "" if cell.value is None else str(cell.value)
            max_len = max(max_len, min(len(value), 80))
        ws.column_dimensions[column].width = max_len + 2
    ws.freeze_panes = "A2"


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run insurance-memory load test against EverOS /add and /search."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--log-file", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=300.0)
    parser.add_argument("--trust-env", action="store_true")
    parser.add_argument("--add-concurrency", type=int, default=10)
    parser.add_argument("--search-concurrency", type=int, default=10)
    parser.add_argument("--flush-concurrency", type=int, default=3)
    parser.add_argument("--settle-seconds", type=float, default=8.0)
    parser.add_argument("--skip-add", action="store_true")
    parser.add_argument("--skip-search", action="store_true")
    parser.add_argument(
        "--flush",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Flush sessions after add so search can recall freshly extracted memories.",
    )
    parser.add_argument("--limit-customers", type=int, default=0)
    parser.add_argument(
        "--session-mode",
        choices=["shared", "per_customer"],
        default="shared",
        help="shared matches one agent session; per_customer avoids session-lock serialization.",
    )
    parser.add_argument(
        "--owner-mode",
        choices=["customer", "agent"],
        default="customer",
        help="customer stores/searches each customer's user memory; agent stores/searches agent memory.",
    )
    parser.add_argument(
        "--search-method",
        choices=["keyword", "vector", "hybrid", "agentic"],
        default="hybrid",
    )
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--include-profile", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv or sys.argv[1:])
    if args.add_concurrency < 1 or args.search_concurrency < 1:
        raise SystemExit("concurrency values must be >= 1")
    if args.flush_concurrency < 1:
        raise SystemExit("--flush-concurrency must be >= 1")
    # Keep a run id in stdout for humans; EverOS response request_id remains
    # the authoritative correlation id for server logs.
    print(f"loadtest_run_id={uuid.uuid4().hex}")
    asyncio.run(run_benchmark(args))


if __name__ == "__main__":
    main()
