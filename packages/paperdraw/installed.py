"""kstack's model wiring for PaperDraw. Installed as interface/installed.py by packages/paperdraw/install.sh.

Upstream ships `installed.example.py` (Opus, Codex Astra, four conversations at once). That is a deliberate spend
decision, so kstack defaults to one Claude family on a Sonnet-class model with one conversation at a time, and every step up is
an explicit key in ~/.config/kstack/env (see config/kstack.env.example):

  KSTACK_PAPERDRAW_FAMILIES      claude, gpt, both or claude,gpt        default: claude
  KSTACK_PAPERDRAW_CLAUDE_MODEL  model alias or id for `claude -p`     default: sonnet
  KSTACK_PAPERDRAW_GPT_MODEL     model for `codex exec` (gpt family)   default: gpt-6.3-terra
  KSTACK_PAPERDRAW_PLACES        conversations at once, 1-4            default: 1

No credentials are read or written here: the programs use their own sign-in.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import claude_code

_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:\-\[\]]{0,63}")
_LIB = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "kstack" / "lib"


def _file_values() -> dict[str, str]:
    """Keys from ~/.config/kstack/env through the shared loader.

    install.sh ships the loader next to this file (interface/kstack_env.py); a copy under
    ~/.local/share/kstack/lib is the fallback. If neither exists the process environment alone is used.
    """
    sys.path.append(str(_LIB))
    try:
        import kstack_env  # type: ignore[import-not-found]
    except ImportError:
        return {}
    finally:
        if sys.path and sys.path[-1] == str(_LIB):
            sys.path.pop()
    return kstack_env.load_file()


_FILE = _file_values()


def _cfg(key: str, default: str) -> str:
    return (os.environ.get(key) or "").strip() or (_FILE.get(key) or "").strip() or default


def _model(key: str, default: str) -> str:
    value = _cfg(key, default)
    if not _MODEL.fullmatch(value):
        raise ValueError(f"{key}={value!r} is not a model name")
    return value


def _places() -> int:
    raw = _cfg("KSTACK_PAPERDRAW_PLACES", "1")
    if not raw.isdigit() or not 1 <= int(raw) <= 4:
        raise ValueError(f"KSTACK_PAPERDRAW_PLACES={raw!r} must be 1-4")
    return int(raw)


def _families() -> list[str]:
    raw = _cfg("KSTACK_PAPERDRAW_FAMILIES", "claude")
    names = ["claude", "gpt"] if raw.strip() == "both" else [n.strip() for n in raw.split(",") if n.strip()]
    if not names or len(names) > 2 or len(set(names)) != len(names) or not set(names) <= {"claude", "gpt"}:
        raise ValueError(f"KSTACK_PAPERDRAW_FAMILIES={names!r} must be claude, gpt or both")
    return names


PLACES = _places()
FAMILIES = {}
for _name in _families():
    if _name == "claude":
        claude_code.MODEL = _model("KSTACK_PAPERDRAW_CLAUDE_MODEL", "sonnet")
        claude_code.PLACES = PLACES
        FAMILIES["claude"] = claude_code
    else:
        import codex
        codex.MODEL = _model("KSTACK_PAPERDRAW_GPT_MODEL", "gpt-6.3-terra")
        codex.PLACES = PLACES
        FAMILIES["gpt"] = codex
