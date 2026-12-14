"""Shared kstack config loader.

Site-specific values (hosts, URLs, SSH targets) never live in this repo. Each
key is read from the process environment first, then from
${XDG_CONFIG_HOME:-~/.config}/kstack/env (KEY=VALUE lines, `#` comments,
optional `export ` prefix and quotes). See config/kstack.env.example.
"""
from __future__ import annotations

import os
from pathlib import Path


class MissingConfig(RuntimeError):
    """A required kstack key is set neither in the environment nor in the file."""


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "kstack" / "env"


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def load_file(path: Path | None = None) -> dict[str, str]:
    path = path or config_path()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return {}
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key.isidentifier():
            continue
        values[key] = _unquote(value.strip())
    return values


def get(key: str, required: bool = True) -> str | None:
    value = (os.environ.get(key) or "").strip() or (load_file().get(key) or "").strip()
    if value:
        return value
    if required:
        raise MissingConfig(f"kstack: {key} is not set; export it or add it to {config_path()} (see config/kstack.env.example)")
    return None


def hub_is_writer() -> bool:
    """True when kstack-apply owns plugins and the settings hooks on this host.

    One opt-in for both: set KSTACK_PLUGINS_WRITER=hub once the hub subscription
    has `plugins: true` (the same flag that makes the hub authoritative for hooks).
    """
    return get("KSTACK_PLUGINS_WRITER", required=False) == "hub"


def hub_owns_hooks() -> bool:
    """True when kstack-hub pushes the agy, pi and opencode hook files (hooks-v2) to this host.

    Opt-in per host, only the literal 1 counts; independent of KSTACK_PLUGINS_WRITER, which covers the
    claude settings hooks. codex hooks stay local either way.
    """
    return get("KSTACK_HUB_OWNS_HOOKS", required=False) == "1"
