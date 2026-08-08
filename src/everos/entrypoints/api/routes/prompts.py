"""Runtime prompt slot management routes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from everos.component.request_context import request_context
from everos.core.persistence import MemoryRoot
from everos.entrypoints.api.utils import extract_request_id
from everos.memory.prompt_slots import PromptLoader
from everos.service.memorize import refresh_prompt_loader

router = APIRouter(prefix="/api/v1/prompts", tags=["prompts"])

_PROMPT_SLOT_RE = re.compile(r"^[a-zA-Z0-9_.-]+$")
_BUNDLED_CONFIG_ROOT = Path(__file__).resolve().parents[3] / "config"
_TARGETS = {
    "episode_extract",
    "boundary_detection",
    "profile_extract",
    "profile_extract_init",
    "profile_extract_update",
}


class PromptSlotData(BaseModel):
    name: str
    enabled: bool
    template: str | None = None
    source: str


class PromptSlotEnvelope(BaseModel):
    request_id: str
    data: PromptSlotData


class PromptSlotListEnvelope(BaseModel):
    request_id: str
    data: list[str]


class UpsertPromptSlotRequest(BaseModel):
    enabled: bool = True
    template: str = Field(default="")


class PromptRuleMatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sender_id_prefix: str | None = None
    sender_id: str | None = None
    app_id: str | None = None
    project_id: str | None = None


class UpsertPromptRuleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    priority: int = 0
    target: Literal[
        "episode_extract",
        "boundary_detection",
        "profile_extract",
        "profile_extract_init",
        "profile_extract_update",
    ] = "episode_extract"
    slot: str = Field(min_length=1)
    match: PromptRuleMatch = Field(default_factory=PromptRuleMatch)


class PromptRuleData(BaseModel):
    id: str
    enabled: bool
    priority: int
    target: Literal[
        "episode_extract",
        "boundary_detection",
        "profile_extract",
        "profile_extract_init",
        "profile_extract_update",
    ]
    slot: str
    match: PromptRuleMatch


class PromptRuleEnvelope(BaseModel):
    request_id: str
    data: PromptRuleData


class PromptRuleListEnvelope(BaseModel):
    request_id: str
    data: list[PromptRuleData]


class DeletePromptRuleData(BaseModel):
    id: str
    deleted: bool


class DeletePromptRuleEnvelope(BaseModel):
    request_id: str
    data: DeletePromptRuleData


def _loader() -> PromptLoader:
    return PromptLoader(
        config_root=_BUNDLED_CONFIG_ROOT,
        user_root=MemoryRoot.default().root,
    )


def _validate_slot_name(name: str) -> None:
    if name in {".", ".."} or not _PROMPT_SLOT_RE.match(name):
        raise HTTPException(
            status_code=422,
            detail=(
                "Prompt slot name may only contain letters, numbers, "
                "underscore, dot and hyphen."
            ),
        )


def _rule_to_data(rule: dict[str, object]) -> PromptRuleData:
    target = rule.get("target", "episode_extract")
    if target not in _TARGETS:
        target = "episode_extract"
    return PromptRuleData(
        id=str(rule["id"]),
        enabled=bool(rule.get("enabled", False)),
        priority=int(rule.get("priority", 0)),
        target=cast(
            Literal[
                "episode_extract",
                "boundary_detection",
                "profile_extract",
                "profile_extract_init",
                "profile_extract_update",
            ],
            target,
        ),
        slot=str(rule.get("slot", "")),
        match=PromptRuleMatch.model_validate(rule.get("match") or {}),
    )


@router.get("/slots", response_model=PromptSlotListEnvelope)
async def list_prompt_slots(request: Request) -> PromptSlotListEnvelope:
    """List bundled and runtime prompt slot names."""
    request_id = extract_request_id(request)
    with request_context(request_id):
        names = _loader().list()
    return PromptSlotListEnvelope(request_id=request_id, data=names)


@router.get("/slots/{name}", response_model=PromptSlotEnvelope)
async def get_prompt_slot(name: str, request: Request) -> PromptSlotEnvelope:
    """Read the effective prompt slot after user override resolution."""
    _validate_slot_name(name)
    request_id = extract_request_id(request)
    with request_context(request_id):
        loader = _loader()
        slot = loader.get(name)
    if slot is None:
        raise HTTPException(status_code=404, detail=f"Prompt slot not found: {name}")
    return PromptSlotEnvelope(
        request_id=request_id,
        data=PromptSlotData(
            name=name,
            enabled=bool(slot.get("enabled", False)),
            template=(
                slot.get("template") if isinstance(slot.get("template"), str) else None
            ),
            source="effective",
        ),
    )


@router.get("/rules", response_model=PromptRuleListEnvelope)
async def list_prompt_rules(request: Request) -> PromptRuleListEnvelope:
    """List runtime prompt selection rules."""
    request_id = extract_request_id(request)
    with request_context(request_id):
        loader = _loader()
        rules = [
            _rule_to_data(rule)
            for rule_id in loader.list_rules()
            if (rule := loader.get_rule(rule_id)) is not None
        ]
    rules.sort(key=lambda rule: (-rule.priority, rule.id))
    return PromptRuleListEnvelope(request_id=request_id, data=rules)


@router.put("/rules/{rule_id}", response_model=PromptRuleEnvelope)
async def put_prompt_rule(
    rule_id: str,
    req: UpsertPromptRuleRequest,
    request: Request,
) -> PromptRuleEnvelope:
    """Create or replace a runtime prompt selection rule."""
    _validate_slot_name(rule_id)
    _validate_slot_name(req.slot)
    request_id = extract_request_id(request)
    with request_context(request_id):
        rule = _loader().save_rule(
            rule_id,
            enabled=req.enabled,
            priority=req.priority,
            target=req.target,
            slot=req.slot,
            match=req.match.model_dump(exclude_none=True),
        )
        refresh_prompt_loader()
    return PromptRuleEnvelope(request_id=request_id, data=_rule_to_data(rule))


@router.delete("/rules/{rule_id}", response_model=DeletePromptRuleEnvelope)
async def delete_prompt_rule(
    rule_id: str,
    request: Request,
) -> DeletePromptRuleEnvelope:
    """Delete a runtime prompt selection rule."""
    _validate_slot_name(rule_id)
    request_id = extract_request_id(request)
    with request_context(request_id):
        deleted = _loader().delete_rule(rule_id)
        refresh_prompt_loader()
    if not deleted:
        raise HTTPException(status_code=404, detail=f"Prompt rule not found: {rule_id}")
    return DeletePromptRuleEnvelope(
        request_id=request_id,
        data=DeletePromptRuleData(id=rule_id, deleted=True),
    )


@router.put("/slots/{name}", response_model=PromptSlotEnvelope)
async def put_prompt_slot(
    name: str,
    req: UpsertPromptSlotRequest,
    request: Request,
) -> PromptSlotEnvelope:
    """Create or replace a runtime prompt slot under the EverOS root."""
    _validate_slot_name(name)
    request_id = extract_request_id(request)
    with request_context(request_id):
        slot = _loader().save(name, enabled=req.enabled, template=req.template)
        refresh_prompt_loader(name)
    return PromptSlotEnvelope(
        request_id=request_id,
        data=PromptSlotData(
            name=name,
            enabled=bool(slot["enabled"]),
            template=str(slot["template"]),
            source="runtime",
        ),
    )
