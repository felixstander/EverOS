"""Prompt slot loader — wraps :class:`YamlConfigLoader` for prompt templates.

Slot file shape::

    # config/prompt_slots/<name>.yaml
    enabled: false
    template: ""

When ``enabled`` is ``True`` and ``template`` is a non-empty string, the
loader returns it as-is; otherwise it returns ``None``. The pipeline
forwards ``None`` directly to algo, where the bundled default prompt is
used (zero override cost).

Two-layer overlay: bundled defaults under ``src/everos/config/prompt_slots/``
plus user/runtime overrides under ``~/.everos/prompt_slots/``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from everos.component.config import YamlConfigLoader
from everos.config import load_settings

_CATEGORY = "prompt_slots"
_RULE_CATEGORY = "prompt_rules"


class PromptLoader:
    """Read prompt template strings from prompt slot yaml files.

    Returns ``None`` when the slot is disabled or the template is empty.
    User/runtime prompt slots override bundled prompt slots, including disabled
    user slots that intentionally turn off a bundled default.
    """

    def __init__(self, config_root: Path, user_root: Path | None = None) -> None:
        self._bundled_loader = YamlConfigLoader(
            root=config_root,
            categories={_CATEGORY: None},
        )
        self._user_root = (
            Path(user_root).expanduser().resolve()
            if user_root is not None
            else load_settings().memory.root.expanduser().resolve()
        )
        self._user_loader = YamlConfigLoader(
            root=self._user_root,
            categories={_CATEGORY: None},
        )
        self._rule_loader = YamlConfigLoader(
            root=self._user_root,
            categories={_RULE_CATEGORY: None},
        )

    def load(self, name: str) -> str | None:
        """Return the override prompt for ``name``, or ``None`` to use algo default.

        ``None`` is returned when any of the following holds:

        - the slot file is missing,
        - the slot file has ``enabled: false`` (or no ``enabled`` key),
        - the ``template`` field is missing or an empty string.
        """
        slot = self.get(name)
        return self._template_from_slot(slot)

    def get(self, name: str) -> dict[str, Any] | None:
        """Return raw slot metadata after overlay resolution."""
        user_slot = self._find_user(name)
        if user_slot is not None:
            return user_slot
        try:
            return self._bundled_loader.find(_CATEGORY, name)
        except FileNotFoundError:
            return None

    def list(self) -> list[str]:
        """Return all prompt slot names available in bundled or user roots."""
        return sorted(
            set(self._bundled_loader.list(_CATEGORY))
            | set(self._user_loader.list(_CATEGORY))
        )

    def save(self, name: str, *, enabled: bool, template: str) -> dict[str, Any]:
        """Persist a runtime/user prompt slot under ``<root>/prompt_slots``."""
        slot = {"enabled": enabled, "template": template}
        slot_dir = self._user_root / _CATEGORY
        slot_dir.mkdir(parents=True, exist_ok=True)
        path = slot_dir / f"{name}.yaml"
        with path.open("w", encoding="utf-8") as fh:
            yaml.safe_dump(slot, fh, allow_unicode=True, sort_keys=False)
        self.refresh(name)
        return slot

    def list_rules(self) -> list[str]:
        """Return runtime prompt rule ids."""
        return self._rule_loader.list(_RULE_CATEGORY)

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        """Return one runtime prompt rule, or ``None`` when absent."""
        try:
            rule = self._rule_loader.find(_RULE_CATEGORY, rule_id)
        except FileNotFoundError:
            return None
        return {"id": rule_id, **rule}

    def save_rule(
        self,
        rule_id: str,
        *,
        enabled: bool,
        priority: int,
        target: str,
        slot: str,
        match: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist a runtime prompt selection rule."""
        rule = {
            "enabled": enabled,
            "priority": priority,
            "target": target,
            "slot": slot,
            "match": match,
        }
        rule_dir = self._user_root / _RULE_CATEGORY
        rule_dir.mkdir(parents=True, exist_ok=True)
        path = rule_dir / f"{rule_id}.yaml"
        with path.open("w", encoding="utf-8") as fh:
            yaml.safe_dump(rule, fh, allow_unicode=True, sort_keys=False)
        self.refresh_rules(rule_id)
        return {"id": rule_id, **rule}

    def delete_rule(self, rule_id: str) -> bool:
        """Delete a runtime prompt rule. Returns ``True`` when removed."""
        path = self._user_root / _RULE_CATEGORY / f"{rule_id}.yaml"
        if not path.exists():
            return False
        path.unlink()
        self.refresh_rules(rule_id)
        return True

    def resolve_slot(
        self,
        *,
        target: str,
        app_id: str,
        project_id: str,
        sender_id: str | None = None,
    ) -> str | None:
        """Return the highest-priority matching prompt slot name."""
        rules: list[dict[str, Any]] = []
        for rule_id in self.list_rules():
            rule = self.get_rule(rule_id)
            if rule is not None:
                rules.append(rule)
        rules.sort(key=lambda r: (-int(r.get("priority", 0)), str(r.get("id", ""))))
        for rule in rules:
            if not rule.get("enabled", False):
                continue
            rule_target = rule.get("target", "episode_extract")
            if rule_target != target:
                continue
            slot = rule.get("slot")
            match = rule.get("match", {})
            if isinstance(slot, str) and isinstance(match, dict) and _rule_matches(
                match,
                sender_id=sender_id,
                app_id=app_id,
                project_id=project_id,
            ):
                return slot
        return None

    def refresh(self, name: str | None = None) -> None:
        """Invalidate cached slot data."""
        if name is None:
            self._bundled_loader.refresh(_CATEGORY)
            self._user_loader.refresh(_CATEGORY)
            self.refresh_rules()
            return
        self._bundled_loader.refresh(_CATEGORY, name)
        self._user_loader.refresh(_CATEGORY, name)

    def refresh_rules(self, rule_id: str | None = None) -> None:
        """Invalidate cached prompt rule data."""
        if rule_id is None:
            self._rule_loader.refresh(_RULE_CATEGORY)
            return
        self._rule_loader.refresh(_RULE_CATEGORY, rule_id)

    def _find_user(self, name: str) -> dict[str, Any] | None:
        try:
            return self._user_loader.find(_CATEGORY, name)
        except FileNotFoundError:
            return None

    @staticmethod
    def _template_from_slot(slot: dict[str, Any] | None) -> str | None:
        if slot is None or not slot.get("enabled", False):
            return None
        template = slot.get("template")
        if not isinstance(template, str) or not template.strip():
            return None
        return template


def _rule_matches(
    match: dict[str, Any],
    *,
    sender_id: str | None,
    app_id: str,
    project_id: str,
) -> bool:
    sender_id_prefix = match.get("sender_id_prefix")
    if isinstance(sender_id_prefix, str) and not (
        sender_id and sender_id.startswith(sender_id_prefix)
    ):
        return False
    exact_sender_id = match.get("sender_id")
    if isinstance(exact_sender_id, str) and sender_id != exact_sender_id:
        return False
    expected_app_id = match.get("app_id")
    if isinstance(expected_app_id, str) and app_id != expected_app_id:
        return False
    expected_project_id = match.get("project_id")
    return not (
        isinstance(expected_project_id, str) and project_id != expected_project_id
    )
