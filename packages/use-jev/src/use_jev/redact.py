"""Mask credentials in text before it leaves the homelab.

sito (https://github.com/kamilrybacki/sito) goes first. It also finds keys without a known shape and short passwords, and puts
`[secret-1a2b]` in their place, so Jev can still tell two of them apart. The patterns below run on what is left. They are also
what remains when sito isn't installed (scripts/install-sito.sh), or doesn't answer in time.

This file exists twice, in jev/jev_gate and in packages/use-jev, because the packages are independent. jev/tests compares them.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

MASK = "[REDACTED]"
# A call takes a few milliseconds. The hooks have two seconds for everything.
SITO_TIMEOUT = 1.0

_TOKEN_PATTERNS = [
    r"tmx_[a-f0-9]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{30,}",
    r"github_pat_[A-Za-z0-9_]{30,}",
    r"glpat-[A-Za-z0-9_-]{20,}",
    r"sbp_[a-f0-9]{30,}",
    r"mcp_[a-z0-9]{20,}",
    r"xox[baprs]-[A-Za-z0-9-]{10,}",
    r"hvs\.[A-Za-z0-9_-]{20,}",
    r"sk-[A-Za-z0-9_-]{20,}",
    r"nvapi-[A-Za-z0-9_-]{20,}",
    r"gsk_[A-Za-z0-9]{20,}",
    r"AKIA[0-9A-Z]{16}",
    r"[0-9]{9,10}:AA[A-Za-z0-9_-]{33,36}",
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)",
]

# What sito has replaced stays as it is.
_NEW = r"(?!\[secret[\]-])"

_CONTEXTUAL = [
    # Authorization headers / bearer tokens: keep the scheme, drop the value.
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[A-Za-z0-9._~+/=-]{16,}"), r"\1 " + MASK),
    (re.compile(r"(?i)(x-[a-z-]*(?:token|key)\s*:\s*)" + _NEW + r"\S+"), r"\1" + MASK),
    # FOO_TOKEN=..., password: ..., --api-key ...
    (
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|PRIVATE_KEY)[A-Z0-9_]*)"
            r"(\s*[=:]\s*)(['\"]?)" + _NEW + r"[^\s'\"]{6,}\3"
        ),
        r"\1\2\3" + MASK + r"\3",
    ),
    (re.compile(r"(?i)(--(?:password|token|secret|api-key)[= ])" + _NEW + r"\S+"), r"\1" + MASK),
    # user:password@host in URLs
    (re.compile(r"(://[^/\s:@]+:)" + _NEW + r"[^@\s/]+@"), r"\1" + MASK + "@"),
]

_TOKENS = re.compile("|".join(f"(?:{p})" for p in _TOKEN_PATTERNS))


_told: set[str] = set()


def _without_sito(why: str) -> None:
    """Says once per process that only the patterns are at work."""
    if why not in _told:
        _told.add(why)
        log.warning("%s, so only known patterns are masked. scripts/install-sito.sh in kstack installs it.", why)


def _find_sito() -> str | None:
    # Hooks often run with a PATH that has no ~/.local/bin.
    return shutil.which("sito") or shutil.which("sito", path=str(Path.home() / ".local" / "bin"))


def _sito(text: str, *arguments: str) -> str | None:
    """What sito prints for this text. None if there is no sito, or something is wrong with it."""
    program = _find_sito()
    if program is None:
        _without_sito("sito isn't installed")
        return None
    try:
        done = subprocess.run(
            [program, *arguments],
            input=text.encode("utf-8", "replace"),
            capture_output=True,
            timeout=SITO_TIMEOUT,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        _without_sito(f"sito failed ({type(exc).__name__})")
        return None
    return done.stdout.decode("utf-8", "replace")


def _patterns(text: str) -> str:
    scrubbed = _TOKENS.sub(MASK, text)
    for pattern, replacement in _CONTEXTUAL:
        scrubbed = pattern.sub(replacement, scrubbed)
    return scrubbed


def _each(value: object) -> object:
    """The patterns on every string in it. On JSON as a whole, they could take a quote away."""
    if isinstance(value, str):
        return _patterns(value)
    if isinstance(value, dict):
        return {_patterns(str(key)): _each(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_each(item) for item in value]
    return value


def redact(text: str) -> str:
    if not text:
        return text
    masked = _sito(text)
    return _patterns(text if masked is None else masked)


def redact_data(state: object) -> object:
    """The same for a string or anything that is valid JSON. There, `{"password": "kitten-7"}` counts, too."""
    if isinstance(state, str):
        return redact(state)
    # `sito hook` masks inside of JSON, and says nothing if there is nothing to mask.
    answer = _sito(json.dumps({"hook_event_name": "PostToolUse", "tool_name": "jev", "tool_response": state}), "hook")
    if answer and answer.strip():
        try:
            state = json.loads(answer)["hookSpecificOutput"]["updatedToolOutput"]
        except (ValueError, KeyError, TypeError):
            pass
    return _each(state)
