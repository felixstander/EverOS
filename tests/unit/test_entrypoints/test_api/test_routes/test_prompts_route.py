"""Runtime prompt slot management route tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from everos.config import load_settings
from everos.entrypoints.api.app import create_app


@pytest.fixture
async def client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setenv("EVEROS_ROOT", str(tmp_path))
    load_settings.cache_clear()

    app = create_app(lifespan_providers=[])
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c

    load_settings.cache_clear()


async def test_put_get_and_list_prompt_slot(
    client: AsyncClient,
    tmp_path: Path,
) -> None:
    resp = await client.put(
        "/api/v1/prompts/slots/episode_extract_agent",
        json={"enabled": True, "template": "你好 {user_name}"},
    )

    assert resp.status_code == 200
    assert resp.json()["data"]["source"] == "runtime"
    slot_path = tmp_path / "prompt_slots" / "episode_extract_agent.yaml"
    assert slot_path.exists()

    resp = await client.get("/api/v1/prompts/slots/episode_extract_agent")
    assert resp.status_code == 200
    assert resp.json()["data"]["template"] == "你好 {user_name}"

    resp = await client.get("/api/v1/prompts/slots")
    assert resp.status_code == 200
    assert "episode_extract_agent" in resp.json()["data"]


async def test_rejects_unsafe_prompt_slot_name(client: AsyncClient) -> None:
    resp = await client.put(
        "/api/v1/prompts/slots/bad~name",
        json={"enabled": True, "template": "x"},
    )

    assert resp.status_code == 422


async def test_put_list_and_delete_prompt_rule(
    client: AsyncClient,
    tmp_path: Path,
) -> None:
    resp = await client.put(
        "/api/v1/prompts/rules/agent_renew",
        json={
            "enabled": True,
            "priority": 100,
            "target": "episode_extract",
            "slot": "episode_extract_agent_wechat",
            "match": {
                "sender_id_prefix": "agent_",
                "app_id": "insurance",
                "project_id": "renew",
            },
        },
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["id"] == "agent_renew"
    assert data["target"] == "episode_extract"
    assert data["match"]["sender_id_prefix"] == "agent_"
    assert data["match"]["app_id"] == "insurance"
    rule_path = tmp_path / "prompt_rules" / "agent_renew.yaml"
    assert rule_path.exists()

    resp = await client.get("/api/v1/prompts/rules")
    assert resp.status_code == 200
    assert [rule["id"] for rule in resp.json()["data"]] == ["agent_renew"]

    resp = await client.delete("/api/v1/prompts/rules/agent_renew")
    assert resp.status_code == 200
    assert resp.json()["data"]["deleted"] is True
    assert not rule_path.exists()


async def test_prompt_rule_rejects_channel_match(client: AsyncClient) -> None:
    resp = await client.put(
        "/api/v1/prompts/rules/agent_renew",
        json={
            "enabled": True,
            "priority": 100,
            "target": "episode_extract",
            "slot": "episode_extract_agent_wechat",
            "match": {
                "channel": "wechat",
                "app_id": "insurance",
                "project_id": "renew",
            },
        },
    )

    assert resp.status_code == 422


async def test_prompt_rule_rejects_role_match(client: AsyncClient) -> None:
    resp = await client.put(
        "/api/v1/prompts/rules/agent_renew",
        json={
            "enabled": True,
            "priority": 100,
            "target": "episode_extract",
            "slot": "episode_extract_agent_wechat",
            "match": {
                "role": "agent",
                "app_id": "insurance",
                "project_id": "renew",
            },
        },
    )

    assert resp.status_code == 422


async def test_put_boundary_prompt_rule_by_app_project(client: AsyncClient) -> None:
    resp = await client.put(
        "/api/v1/prompts/rules/insurance_boundary",
        json={
            "enabled": True,
            "priority": 100,
            "target": "boundary_detection",
            "slot": "boundary_detection_insurance_renew",
            "match": {
                "sender_id_prefix": "customer_",
                "app_id": "insurance",
                "project_id": "renew",
            },
        },
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["target"] == "boundary_detection"
    assert data["slot"] == "boundary_detection_insurance_renew"
    assert data["match"]["sender_id_prefix"] == "customer_"
    assert data["match"]["app_id"] == "insurance"
    assert data["match"]["project_id"] == "renew"


async def test_put_profile_prompt_rule_by_app_project_sender_prefix(
    client: AsyncClient,
) -> None:
    resp = await client.put(
        "/api/v1/prompts/rules/insurance_profile_customer",
        json={
            "enabled": True,
            "priority": 100,
            "target": "profile_extract_init",
            "slot": "profile_extract_init_insurance_renew_customer",
            "match": {
                "sender_id_prefix": "customer_",
                "app_id": "insurance",
                "project_id": "renew",
            },
        },
    )

    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["target"] == "profile_extract_init"
    assert data["slot"] == "profile_extract_init_insurance_renew_customer"
    assert data["match"]["sender_id_prefix"] == "customer_"
