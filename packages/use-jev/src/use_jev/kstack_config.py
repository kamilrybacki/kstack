"""Shared kstack configuration: environment variables win over `~/.config/kstack/env`.

The env file uses `KEY=VALUE` lines. Blank lines and lines starting with `#` are ignored.
A value may be wrapped in matching single or double quotes, which are stripped.
Settings are read at call time, never at import time, so the package imports without config.
"""

from __future__ import annotations

import os
from pathlib import Path


class ConfigError(RuntimeError):
    """A required kstack setting is missing from both the environment and the env file."""


def config_file_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "kstack" / "env"


def _parse_env_file(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def require_setting(key: str) -> str:
    """Return `key` from the environment, else from the env file; raise ConfigError if neither has it."""
    from_env = os.environ.get(key, "").strip()
    if from_env:
        return from_env
    path = config_file_path()
    from_file = _parse_env_file(path).get(key, "").strip()
    if from_file:
        return from_file
    raise ConfigError(
        f"missing required setting {key}: set the {key} environment variable "
        f"or add a line {key}=... to {path}"
    )
