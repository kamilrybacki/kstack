"""Execution host routing: decide whether a task belongs on `main-host` (inside homelab Linux)
or `laptop` (native Windows workstation), or can run on `either`.

Deterministic rules handle unambiguous OS/infra requirements (e.g. ansible-playbook,
systemd, Docker daemon, Windows PowerShell/Registry/WinGet/GUI). Everything else is
classified by Jev with calibrated probabilities and an `other` escape option.
"""

from __future__ import annotations

import re

from . import client
from .redact import redact

HOSTS = ("main-host", "laptop", "either")
FIELD_CHARS = 1500
P_OTHER_UNSURE = 0.5
P_HOST_CONFIDENT = 0.55

_LW_MAIN_SIGNALS = re.compile(
    r"\b(ansible-playbook|ansible-vault|ansible-galaxy|systemctl|journalctl|dockerd|docker\s+compose|"
    r"k3s|longhorn|vault\s+kv|apt-get|dpkg|crontab|/etc/fstab|/mnt/nas)\b",
    re.IGNORECASE,
)
_LAPTOP_SIGNALS = re.compile(
    r"\b(powershell|winget|icacls|robocopy|regedit|hkcu:|hklm:|windows\s+explorer|autohotkey|"
    r"surface|desktop\s+app|playwright\s+headed|browser\s+window|c:\\\\|c:/users/)\b",
    re.IGNORECASE,
)

QUESTION = client.choice(
    "Where should this task execute? Choose `main-host` if it needs Linux/homelab internals "
    "(Ansible, Docker, systemd, local Vault/LAN daemons, bulk NAS I/O on /mnt/nas, Linux-only "
    "toolchains or long-running background jobs). Choose `laptop` if it needs the native Windows "
    "workstation (PowerShell, WinGet, Windows registry/UI/desktop apps, local C:\\ files, local "
    "browser/presentations). Choose `either` if it is pure code, git, docs, review, or API/MCP "
    "work that runs equally well on either machine.",
    {
        "main-host": "Requires Linux or inside-the-homelab execution: Ansible playbooks, Docker/containers, "
                   "systemd units, local LAN/Vault access, heavy Linux builds, or direct /mnt/nas I/O.",
        "laptop": "Requires the native Windows workstation: PowerShell/WinGet/Windows settings, GUI/browser "
                  "automation, local Windows files, desktop apps, or interactive local dev.",
        "either": "Platform-agnostic work (normal coding, refactoring, tests, code review, docs, git/PRs, "
                  "or remote MCP calls) that can run on whichever host the caller is already on.",
        "other": "Cannot determine the target execution host from the description.",
    },
)


def detect_rule(task: str, files: list[str] | None = None) -> tuple[str, str] | None:
    """Return (host, reason) when an explicit OS/infra signal unambiguously picks a host."""
    haystack = task + "\n" + "\n".join(files or [])
    lw_hit = _LW_MAIN_SIGNALS.search(haystack)
    lap_hit = _LAPTOP_SIGNALS.search(haystack)
    if lw_hit and not lap_hit:
        return "main-host", f"rule: matched Linux/infra signal '{lw_hit.group(0)}'"
    if lap_hit and not lw_hit:
        return "laptop", f"rule: matched Windows/desktop signal '{lap_hit.group(0)}'"
    return None


def pick_host(probs: dict[str, float]) -> tuple[str, str | None]:
    if not probs or probs.get("other", 0.0) >= P_OTHER_UNSURE:
        return "either", "host unclear -> either (stay on current host)"
    best = max(HOSTS, key=lambda h: probs.get(h, 0.0))
    if best != "either" and probs.get(best, 0.0) < P_HOST_CONFIDENT:
        return "either", f"{best} probability below {P_HOST_CONFIDENT} -> either"
    return best, None


def format_result(
    choice_host: str,
    *,
    current_host: str = "laptop",
    source: str = "jev",
    reason: str | None = None,
    probabilities: dict[str, float] | None = None,
) -> dict:
    effective = current_host if choice_host == "either" else choice_host
    needs_remote = effective != current_host
    hc_prefix = f"hc run --bg --on {effective}" if needs_remote else "hc run --bg"
    return {
        "host": effective,
        "preference": choice_host,
        "current_host": current_host,
        "remote": needs_remote,
        "hc_prefix": hc_prefix,
        "source": source,
        "reason": reason,
        "probabilities": {k: round(float(v), 2) for k, v in (probabilities or {}).items()},
    }


def choose_host(
    task: str,
    files: list[str] | None = None,
    *,
    current_host: str = "laptop",
    timeout: float = 10.0,
) -> dict:
    clean_task = redact(task)[:FIELD_CHARS]
    file_list = list(files or [])[:50]
    rule = detect_rule(clean_task, file_list)
    if rule:
        return format_result(rule[0], current_host=current_host, source="rule", reason=rule[1])
    try:
        answers = client.ask(
            {"task": clean_task, "files": file_list, "current_host": current_host},
            {"host": QUESTION},
            timeout=timeout,
        )
    except client.JevError as exc:
        return format_result("either", current_host=current_host, source="jev-error", reason=str(exc))
    raw_probs = (answers.get("host") or {}).get("probabilities") or {}
    probs = {k: float(v) for k, v in raw_probs.items() if isinstance(v, (int, float))}
    picked, reason = pick_host(probs)
    return format_result(picked, current_host=current_host, source="jev", reason=reason, probabilities=probs)
