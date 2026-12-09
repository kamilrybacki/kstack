"""Execution host routing: decide whether a task belongs on the homelab Linux host (`KSTACK_MAIN_HOST`)
or `laptop` (native Windows workstation), or can run on `either`.

Deterministic rules handle unambiguous OS/infra requirements (e.g. ansible-playbook,
systemd, Docker daemon, Windows PowerShell/Registry/WinGet/GUI). Everything else is
classified by Jev with calibrated probabilities and an `other` escape option.

The main host name comes from the kstack config (env var or `~/.config/kstack/env`) and is
resolved at call time, so this module imports without any configuration.
"""

from __future__ import annotations

import re

from . import client
from .kstack_config import require_setting
from .redact import redact

MAIN_HOST_KEY = "KSTACK_MAIN_HOST"
FIELD_CHARS = 1500
P_OTHER_UNSURE = 0.5
P_HOST_CONFIDENT = 0.55

# NAS mounts are `/mnt/<name>`; single-letter mounts (`/mnt/c/`, WSL drives) are the laptop side.
_MAIN_SIGNALS = re.compile(
    r"\b(ansible-playbook|ansible-vault|ansible-galaxy|systemctl|journalctl|dockerd|docker\s+compose|"
    r"k3s|longhorn|vault\s+kv|apt-get|dpkg|crontab|/etc/fstab)\b|/mnt/(?![a-z]/)[\w.-]+",
    re.IGNORECASE,
)
_LAPTOP_SIGNALS = re.compile(
    r"\b(powershell|winget|icacls|robocopy|regedit|hkcu:|hklm:|windows\s+explorer|autohotkey|"
    r"surface|desktop\s+app|playwright\s+headed|browser\s+window|c:\\\\|c:/users/)\b",
    re.IGNORECASE,
)


def main_host() -> str:
    """Name of the homelab Linux host as herdr knows it. Raises ConfigError when unset."""
    return require_setting(MAIN_HOST_KEY)


def hosts(main: str) -> tuple[str, str, str]:
    return (main, "laptop", "either")


def host_question() -> dict:
    """Jev host choice; the main host option is keyed by the configured name."""
    main = main_host()
    return client.choice(
        f"Where should this task execute? Choose `{main}` (the homelab Linux host) if it needs Linux/homelab "
        "internals (Ansible, Docker, systemd, local Vault/LAN daemons, bulk NAS I/O on /mnt/ NAS mounts, "
        "Linux-only toolchains or long-running background jobs). Choose `laptop` if it needs the native Windows "
        "workstation (PowerShell, WinGet, Windows registry/UI/desktop apps, local C:\\ files, local "
        "browser/presentations). Choose `either` if it is pure code, git, docs, review, or API/MCP "
        "work that runs equally well on either machine.",
        {
            main: "Requires Linux or inside-the-homelab execution: Ansible playbooks, Docker/containers, "
                  "systemd units, local LAN/Vault access, heavy Linux builds, or direct NAS mount I/O.",
            "laptop": "Requires the native Windows workstation: PowerShell/WinGet/Windows settings, GUI/browser "
                      "automation, local Windows files, desktop apps, or interactive local dev.",
            "either": "Platform-agnostic work (normal coding, refactoring, tests, code review, docs, git/PRs, "
                      "or remote MCP calls) that can run on whichever host the caller is already on.",
            "other": "Cannot determine the target execution host from the description.",
        },
    )


def detect_rule(task: str, files: list[str] | None = None) -> tuple[str, str] | None:
    """Return (host, reason) when an explicit OS/infra signal unambiguously picks a host.

    Needs the main host name only when the main-host signal is the one that matched.
    """
    haystack = task + "\n" + "\n".join(files or [])
    main_hit = _MAIN_SIGNALS.search(haystack)
    lap_hit = _LAPTOP_SIGNALS.search(haystack)
    if main_hit and not lap_hit:
        return main_host(), f"rule: matched Linux/infra signal '{main_hit.group(0)}'"
    if lap_hit and not main_hit:
        return "laptop", f"rule: matched Windows/desktop signal '{lap_hit.group(0)}'"
    return None


def pick_host(probs: dict[str, float], main: str) -> tuple[str, str | None]:
    if not probs or probs.get("other", 0.0) >= P_OTHER_UNSURE:
        return "either", "host unclear -> either (stay on current host)"
    best = max(hosts(main), key=lambda h: probs.get(h, 0.0))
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
    question = host_question()
    try:
        answers = client.ask(
            {"task": clean_task, "files": file_list, "current_host": current_host},
            {"host": question},
            timeout=timeout,
        )
    except client.JevError as exc:
        return format_result("either", current_host=current_host, source="jev-error", reason=str(exc))
    raw_probs = (answers.get("host") or {}).get("probabilities") or {}
    probs = {k: float(v) for k, v in raw_probs.items() if isinstance(v, (int, float))}
    picked, reason = pick_host(probs, main_host())
    return format_result(picked, current_host=current_host, source="jev", reason=reason, probabilities=probs)
