"""Service URL configuration for non-OpenAI protocol providers."""

from __future__ import annotations

import configparser
import os
from pathlib import Path

_CONFIG_DIR = Path(__file__).parent


def current_env() -> str:
    """Return the deployment environment name used for service URLs."""
    env = os.environ.get("ENV", "stg").strip().lower()
    return "prd" if env == "prd" else "stg"


class ServiceConfig:
    """Read provider endpoint URLs from ``config_<env>.conf`` files.

    Environment variables override file values. For a call like
    ``get("kunpeng", "chat_url")``, the override name is
    ``KUNPENG_CHAT_URL``.
    """

    def __init__(self, env: str | None = None) -> None:
        self.env = (env or current_env()).strip().lower()
        self.path = _CONFIG_DIR / f"config_{self.env}.conf"
        self._config = configparser.ConfigParser()
        self._config.read(self.path, encoding="utf-8")

    def get(self, section: str, option: str, fallback: str | None = None) -> str:
        env_key = f"{section}_{option}".upper()
        env_value = os.environ.get(env_key)
        if env_value is not None:
            return env_value
        return self._config.get(section, option, fallback=fallback)
