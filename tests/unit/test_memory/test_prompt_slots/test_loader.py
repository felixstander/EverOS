"""``PromptLoader.load`` — returns template iff enabled + non-empty."""

from __future__ import annotations

from pathlib import Path

from everos.memory.prompt_slots.loader import PromptLoader


def _write_slot(root: Path, name: str, content: str) -> None:
    slot_dir = root / "prompt_slots"
    slot_dir.mkdir(parents=True, exist_ok=True)
    (slot_dir / f"{name}.yaml").write_text(content)


def test_returns_none_when_file_missing(tmp_path: Path) -> None:
    loader = PromptLoader(tmp_path)
    assert loader.load("boundary_detection") is None


def test_returns_none_when_disabled(tmp_path: Path) -> None:
    _write_slot(tmp_path, "x", "enabled: false\ntemplate: 'hello'\n")
    loader = PromptLoader(tmp_path)
    assert loader.load("x") is None


def test_returns_none_when_enabled_key_absent(tmp_path: Path) -> None:
    _write_slot(tmp_path, "x", "template: 'hello'\n")
    loader = PromptLoader(tmp_path)
    assert loader.load("x") is None


def test_returns_none_when_template_empty(tmp_path: Path) -> None:
    _write_slot(tmp_path, "x", "enabled: true\ntemplate: ''\n")
    loader = PromptLoader(tmp_path)
    assert loader.load("x") is None


def test_returns_none_when_template_whitespace(tmp_path: Path) -> None:
    _write_slot(tmp_path, "x", "enabled: true\ntemplate: '   '\n")
    loader = PromptLoader(tmp_path)
    assert loader.load("x") is None


def test_returns_none_when_template_missing(tmp_path: Path) -> None:
    _write_slot(tmp_path, "x", "enabled: true\n")
    loader = PromptLoader(tmp_path)
    assert loader.load("x") is None


def test_returns_template_when_enabled_and_non_empty(tmp_path: Path) -> None:
    _write_slot(tmp_path, "x", "enabled: true\ntemplate: 'detect now'\n")
    loader = PromptLoader(tmp_path)
    assert loader.load("x") == "detect now"


def test_user_slot_overrides_bundled_slot(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    _write_slot(bundled, "x", "enabled: true\ntemplate: 'bundled'\n")
    _write_slot(user, "x", "enabled: true\ntemplate: 'runtime'\n")
    loader = PromptLoader(bundled, user_root=user)
    assert loader.load("x") == "runtime"


def test_disabled_user_slot_overrides_bundled_slot(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    _write_slot(bundled, "x", "enabled: true\ntemplate: 'bundled'\n")
    _write_slot(user, "x", "enabled: false\ntemplate: 'runtime'\n")
    loader = PromptLoader(bundled, user_root=user)
    assert loader.load("x") is None


def test_save_persists_runtime_slot_and_refreshes_cache(tmp_path: Path) -> None:
    bundled = tmp_path / "bundled"
    user = tmp_path / "user"
    loader = PromptLoader(bundled, user_root=user)

    loader.save("x", enabled=True, template="你好")

    assert loader.load("x") == "你好"
    assert "x" in loader.list()


def test_prompt_rule_resolves_highest_priority_matching_slot(tmp_path: Path) -> None:
    loader = PromptLoader(tmp_path / "bundled", user_root=tmp_path / "user")
    loader.save_rule(
        "generic_agent",
        enabled=True,
        priority=10,
        target="episode_extract",
        slot="episode_extract_agent",
        match={"sender_id_prefix": "agent_"},
    )
    loader.save_rule(
        "insurance_agent",
        enabled=True,
        priority=100,
        target="episode_extract",
        slot="episode_extract_agent_insurance",
        match={
            "sender_id_prefix": "agent_",
            "app_id": "insurance",
            "project_id": "renew",
        },
    )

    assert (
        loader.resolve_slot(
            target="episode_extract",
            sender_id="agent_xiaomei_001",
            app_id="insurance",
            project_id="renew",
        )
        == "episode_extract_agent_insurance"
    )


def test_prompt_rule_delete_removes_runtime_rule(tmp_path: Path) -> None:
    loader = PromptLoader(tmp_path / "bundled", user_root=tmp_path / "user")
    loader.save_rule(
        "agent",
        enabled=True,
        priority=10,
        target="episode_extract",
        slot="episode_extract_agent",
        match={"sender_id_prefix": "agent_"},
    )

    assert loader.delete_rule("agent") is True
    assert loader.get_rule("agent") is None


def test_prompt_rule_can_resolve_boundary_by_app_project(tmp_path: Path) -> None:
    loader = PromptLoader(tmp_path / "bundled", user_root=tmp_path / "user")
    loader.save_rule(
        "insurance_boundary",
        enabled=True,
        priority=100,
        target="boundary_detection",
        slot="boundary_detection_insurance_renew",
        match={
            "sender_id_prefix": "customer_",
            "app_id": "insurance",
            "project_id": "renew",
        },
    )

    assert (
        loader.resolve_slot(
            target="boundary_detection",
            sender_id="customer_sunshuai_001",
            app_id="insurance",
            project_id="renew",
        )
        == "boundary_detection_insurance_renew"
    )
    assert (
        loader.resolve_slot(
            target="episode_extract",
            sender_id="customer_sunshuai_001",
            app_id="insurance",
            project_id="renew",
        )
        is None
    )


def test_template_must_be_string(tmp_path: Path) -> None:
    """Non-string ``template`` (e.g. accidental int) is treated as None."""
    _write_slot(tmp_path, "x", "enabled: true\ntemplate: 42\n")
    loader = PromptLoader(tmp_path)
    assert loader.load("x") is None
