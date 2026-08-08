#!/usr/bin/env python3
"""Analyze raw deal conversation text and store results in EverOS Knowledge.

Usage:
    export OPENROUTER_API_KEY=sk-or-...
    export EVEROS_BASE_URL=http://127.0.0.1:8000/api/v1

    # Run bundled success/failure txt examples.
    python use-cases/deal_analysis_knowledge/analyze_and_store.py

    # One custom transcript, with outcome supplied by argparse.
    python use-cases/deal_analysis_knowledge/analyze_and_store.py \
      --conversation-txt ./call.txt --outcome success

    # Multiple custom transcripts.
    python use-cases/deal_analysis_knowledge/analyze_and_store.py \
      --input ./success_call.txt:success \
      --input ./failed_chat.txt:failure

    # Inspect model output without POSTing to EverOS.
    python use-cases/deal_analysis_knowledge/analyze_and_store.py --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

try:
    import httpx
except ImportError as exc:
    print(f"httpx not installed: {exc}. Run: uv pip install httpx")
    sys.exit(1)


Outcome = Literal["success", "failure"]

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_PROMPT = SCRIPT_DIR / "deal_analysis_prompt.md"
DEFAULT_TRANSCRIPTS: list[tuple[Path, Outcome]] = [
    (SCRIPT_DIR / "data" / "success_deal_conversation.txt", "success"),
    (SCRIPT_DIR / "data" / "failed_deal_conversation.txt", "failure"),
]

_LINE_RE = re.compile(
    r"^\s*(?P<time>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})\s+"
    r"(?P<speaker>[^:：]{1,32})\s*[:：]\s*(?P<text>.*)\s*$"
)
_AGENT_WORDS = ("坐席", "客服", "顾问", "销售", "agent", "assistant")
_CUSTOMER_WORDS = ("用户", "客户", "顾客", "customer", "user")
_ANALYSIS_FIELDS = {
    "title",
    "summary",
    "customer_profile",
    "deal_factors",
    "failure_factors",
    "turning_points",
    "best_practices",
    "evidence_quotes",
}


@dataclass(frozen=True)
class TranscriptInput:
    path: Path
    outcome: Outcome


def load_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def normalize_speaker(raw: str) -> str:
    lower = raw.strip().lower()
    if any(word in lower for word in _AGENT_WORDS):
        return "agent"
    if any(word in lower for word in _CUSTOMER_WORDS):
        return "customer"
    return lower or "unknown"


def parse_dialogue_text(text: str) -> list[dict[str, str]]:
    """Parse loose transcript lines: ``time role: text``.

    Lines that do not match the pattern are treated as continuation text for
    the previous message. This makes copied ASR/chat exports a little more
    forgiving without trying to be clever.
    """
    messages: list[dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _LINE_RE.match(line)
        if match:
            messages.append(
                {
                    "time": match.group("time"),
                    "speaker": normalize_speaker(match.group("speaker")),
                    "raw_speaker": match.group("speaker").strip(),
                    "text": match.group("text").strip(),
                }
            )
        elif messages:
            messages[-1]["text"] = f"{messages[-1]['text']}\n{line}".strip()
        else:
            messages.append(
                {
                    "time": "",
                    "speaker": "unknown",
                    "raw_speaker": "unknown",
                    "text": line,
                }
            )
    return messages


def build_model_input(
    *,
    path: Path,
    outcome: Outcome,
    channel: str,
    product: str,
) -> dict[str, Any]:
    dialogue_text = load_text(path)
    case_id = path.stem
    return {
        "case_id": case_id,
        "outcome": outcome,
        "channel": channel,
        "product": product,
        "source_name": path.name,
        "dialogue_text": dialogue_text,
        "messages": parse_dialogue_text(dialogue_text),
    }


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse model output, tolerating accidental prose around the JSON object."""
    stripped = text.strip()
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end < start:
            raise
        parsed = json.loads(stripped[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("model output must be a JSON object")
    return parsed


def normalize_analysis_payload(
    analysis: dict[str, Any],
    model_input: dict[str, Any],
    *,
    app_id: str,
    project_id: str,
) -> dict[str, Any]:
    """Fill stable defaults required by /knowledge/analysis."""
    case_id = str(model_input["case_id"])
    outcome = str(model_input["outcome"])
    if outcome not in {"success", "failure"}:
        raise ValueError(f"invalid outcome for {case_id}: {outcome!r}")

    category_id = (
        "transaction_success" if outcome == "success" else "transaction_failure"
    )
    labels = list(analysis.get("analysis_tags") or analysis.get("content_labels") or [])
    for label in (
        f"outcome:{outcome}",
        f"channel:{model_input['channel']}",
        f"product:{model_input['product']}",
    ):
        if label not in labels:
            labels.append(label)

    payload = {key: analysis[key] for key in _ANALYSIS_FIELDS if key in analysis}
    storage_title = build_storage_title(model_input)
    payload.update(
        {
            "case_id": case_id,
            "outcome": outcome,
            "category_id": category_id,
            "title": storage_title,
            "source_name": model_input["source_name"],
            "source_type": "deal_analysis",
            "content_labels": labels,
            "app_id": app_id,
            "project_id": project_id,
        }
    )
    payload.setdefault("summary", "")
    payload.setdefault("customer_profile", {})
    payload.setdefault("deal_factors", [])
    payload.setdefault("failure_factors", [])
    payload.setdefault("turning_points", [])
    payload.setdefault("best_practices", [])
    payload.setdefault("evidence_quotes", [])
    return payload


def build_storage_title(model_input: dict[str, Any]) -> str:
    """ASCII title used by EverOS as the knowledge document directory name."""
    case_id = str(model_input["case_id"])
    outcome = str(model_input["outcome"])
    case_date = extract_case_date(model_input)
    return f"{case_date}_{case_id}_{outcome}"


def extract_case_date(model_input: dict[str, Any]) -> str:
    """Return YYYY-MM-DD from the first parsed message, falling back to today."""
    messages = model_input.get("messages") or []
    for message in messages:
        raw_time = str(message.get("time", ""))
        match = re.match(r"^\d{4}-\d{2}-\d{2}", raw_time)
        if match:
            return match.group(0)
    return date.today().isoformat()


def write_markdown_report(payload: dict[str, Any], output_path: Path) -> None:
    """Write a single human-readable markdown report for the model result."""
    output_path.write_text(build_markdown_report(payload), encoding="utf-8")


def build_markdown_report(payload: dict[str, Any]) -> str:
    """Build a single human-readable markdown report for the model result."""
    lines = [
        f"# {payload['title']}",
        "",
        f"- case_id: `{payload['case_id']}`",
        f"- outcome: `{payload['outcome']}`",
        f"- category_id: `{payload['category_id']}`",
        f"- source_name: `{payload['source_name']}`",
        f"- labels: {', '.join(payload.get('content_labels', []))}",
        "",
        "## Summary",
        "",
        str(payload.get("summary", "")),
        "",
        "## Customer Profile",
        "",
        "```json",
        json.dumps(payload.get("customer_profile", {}), ensure_ascii=False, indent=2),
        "```",
        "",
        "## Deal Factors",
        "",
        format_factor_section(payload.get("deal_factors", []), "暂无。"),
        "",
        "## Failure Factors",
        "",
        format_factor_section(payload.get("failure_factors", []), "暂无。"),
        "",
        "## Turning Points",
        "",
        format_turning_points(payload.get("turning_points", [])),
        "",
        "## Evidence Quotes",
        "",
        format_evidence_quotes(payload.get("evidence_quotes", [])),
        "",
        "## Best Practices",
        "",
        format_string_list(payload.get("best_practices", []), "暂无。"),
        "",
    ]
    return "\n".join(lines)


def format_factor_section(items: list[dict[str, Any]], empty: str) -> str:
    if not items:
        return empty
    lines: list[str] = []
    for item in items:
        impact = f" ({item.get('impact')})" if item.get("impact") else ""
        lines.append(f"- {item.get('factor', '')}{impact}")
        if item.get("evidence"):
            lines.append(f"  - evidence: {item['evidence']}")
    return "\n".join(lines)


def format_turning_points(items: list[dict[str, Any]]) -> str:
    if not items:
        return "暂无。"
    lines: list[str] = []
    for item in items:
        prefix = f"{item.get('time')} " if item.get("time") else ""
        lines.append(f"- {prefix}{item.get('event', '')}")
        if item.get("reason"):
            lines.append(f"  - reason: {item['reason']}")
    return "\n".join(lines)


def format_evidence_quotes(items: list[dict[str, Any]]) -> str:
    if not items:
        return "暂无。"
    lines: list[str] = []
    for item in items:
        attrs = [
            str(item[key])
            for key in ("time", "speaker", "channel")
            if item.get(key)
        ]
        prefix = f"{' / '.join(attrs)}: " if attrs else ""
        lines.append(f"- {prefix}{item.get('text', '')}")
    return "\n".join(lines)


def format_string_list(items: list[str], empty: str) -> str:
    if not items:
        return empty
    return "\n".join(f"- {item}" for item in items)


class OpenRouterClient:
    def __init__(
        self,
        *,
        api_key: str,
        model: str,
        base_url: str = "https://openrouter.ai/api/v1",
        timeout: float = 90.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(timeout=timeout)

    async def analyze(self, prompt: str, model_input: dict[str, Any]) -> dict[str, Any]:
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": prompt},
                {
                    "role": "user",
                    "content": json.dumps(model_input, ensure_ascii=False, indent=2),
                },
            ],
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "reasoning": {"enabled": False},
        }
        resp = await self._client.post(
            f"{self.base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json=body,
        )
        resp.raise_for_status()
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        return extract_json_object(content)

    async def close(self) -> None:
        await self._client.aclose()


class EverOSKnowledgeClient:
    def __init__(
        self, *, base_url: str, api_key: str = "", timeout: float = 60.0
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._client = httpx.AsyncClient(timeout=timeout)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    async def store_analysis(self, payload: dict[str, Any]) -> dict[str, Any]:
        resp = await self._client.post(
            f"{self.base_url}/knowledge/analysis",
            headers=self._headers(),
            json=payload,
        )
        try:
            body = resp.json()
        except Exception:
            body = {"raw": resp.text}
        if resp.status_code not in {200, 201}:
            raise RuntimeError(
                f"EverOS /knowledge/analysis failed: {resp.status_code} {body}"
            )
        if not isinstance(body, dict):
            raise ValueError("EverOS response must be a JSON object")
        return body

    async def close(self) -> None:
        await self._client.aclose()


def parse_input_spec(raw: str) -> TranscriptInput:
    """Parse ``PATH:success`` / ``PATH:failure`` CLI values."""
    if ":" not in raw:
        raise argparse.ArgumentTypeError("expected PATH:success or PATH:failure")
    path_raw, outcome_raw = raw.rsplit(":", 1)
    if outcome_raw not in {"success", "failure"}:
        raise argparse.ArgumentTypeError("outcome must be success or failure")
    return TranscriptInput(Path(path_raw), outcome_raw)  # type: ignore[arg-type]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Analyze raw success/failure deal conversation text and store it in "
            "EverOS Knowledge."
        )
    )
    parser.add_argument(
        "--input",
        action="append",
        type=parse_input_spec,
        help=(
            "Transcript spec in PATH:success or PATH:failure form. Can be "
            "repeated. Defaults to bundled txt fixtures."
        ),
    )
    parser.add_argument(
        "--conversation-txt",
        type=Path,
        help="Single transcript txt path. Requires --outcome.",
    )
    parser.add_argument(
        "--outcome",
        choices=("success", "failure"),
        help="Outcome for --conversation-txt.",
    )
    parser.add_argument(
        "--channel",
        default=os.environ.get("DEAL_ANALYSIS_CHANNEL", "phone"),
        help="Conversation channel label passed to the model, e.g. phone/chat.",
    )
    parser.add_argument(
        "--product",
        default=os.environ.get("DEAL_ANALYSIS_PRODUCT", "car_insurance_renewal"),
        help="Product/scenario label passed to the model.",
    )
    parser.add_argument(
        "--prompt",
        type=Path,
        default=DEFAULT_PROMPT,
        help="Prompt template path.",
    )
    parser.add_argument(
        "--openrouter-model",
        default=os.environ.get("OPENROUTER_MODEL", "openai/gpt-4.1-mini"),
        help="OpenRouter model id.",
    )
    parser.add_argument(
        "--openrouter-base-url",
        default=os.environ.get("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        help="OpenRouter API base URL.",
    )
    parser.add_argument(
        "--everos-base-url",
        default=os.environ.get("EVEROS_BASE_URL", "http://127.0.0.1:8000/api/v1"),
        help="EverOS API v1 base URL.",
    )
    parser.add_argument(
        "--app-id",
        default=os.environ.get("EVEROS_APP_ID", "sales"),
        help="EverOS app_id for Knowledge scope.",
    )
    parser.add_argument(
        "--project-id",
        default=os.environ.get("EVEROS_PROJECT_ID", "deal_analysis"),
        help="EverOS project_id for Knowledge scope.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=SCRIPT_DIR / "outputs",
        help="Directory where model analysis JSON outputs are saved.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Call OpenRouter and write outputs, but do not POST to EverOS.",
    )
    args = parser.parse_args()
    if args.conversation_txt and not args.outcome:
        parser.error("--conversation-txt requires --outcome")
    if args.outcome and not args.conversation_txt:
        parser.error("--outcome is only valid with --conversation-txt")
    if args.input and args.conversation_txt:
        parser.error("use either --input or --conversation-txt, not both")
    return args


def resolve_transcripts(args: argparse.Namespace) -> list[TranscriptInput]:
    if args.input:
        return args.input
    if args.conversation_txt:
        return [TranscriptInput(args.conversation_txt, args.outcome)]
    return [TranscriptInput(path, outcome) for path, outcome in DEFAULT_TRANSCRIPTS]


async def main() -> int:
    args = parse_args()
    openrouter_api_key = os.environ.get("OPENROUTER_API_KEY", "")
    everos_api_key = os.environ.get("EVEROS_API_KEY", "")
    if not openrouter_api_key:
        print("OPENROUTER_API_KEY is required.")
        return 2

    prompt = load_text(args.prompt)
    transcripts = resolve_transcripts(args)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    openrouter = OpenRouterClient(
        api_key=openrouter_api_key,
        model=args.openrouter_model,
        base_url=args.openrouter_base_url,
    )
    everos = EverOSKnowledgeClient(
        base_url=args.everos_base_url,
        api_key=everos_api_key,
    )

    try:
        for item in transcripts:
            model_input = build_model_input(
                path=item.path,
                outcome=item.outcome,
                channel=args.channel,
                product=args.product,
            )
            case_id = str(model_input["case_id"])
            print(
                f"Analyzing {case_id} ({item.outcome}) "
                f"with {args.openrouter_model}..."
            )
            analysis = await openrouter.analyze(prompt, model_input)
            payload = normalize_analysis_payload(
                analysis,
                model_input,
                app_id=args.app_id,
                project_id=args.project_id,
            )
            payload["analysis_report_markdown"] = build_markdown_report(payload)

            storage_title = str(payload["title"])
            json_output_path = args.output_dir / f"{storage_title}.analysis.json"
            md_output_path = args.output_dir / f"{storage_title}.analysis.md"
            json_output_path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            write_markdown_report(payload, md_output_path)
            print(f"Saved analysis payload: {json_output_path}")
            print(f"Saved markdown report: {md_output_path}")

            if args.dry_run:
                print("Dry-run enabled; skipped EverOS POST.")
                continue

            result = await everos.store_analysis(payload)
            data = result.get("data", {})
            print(
                "Stored in EverOS Knowledge: "
                f"doc_id={data.get('doc_id')} "
                f"category_id={data.get('category_id')} "
                f"topic_count={data.get('topic_count')}"
            )
    finally:
        await openrouter.close()
        await everos.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
