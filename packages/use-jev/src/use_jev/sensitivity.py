"""Data-sensitivity classification (fail-closed: open / standard / restricted)."""

from __future__ import annotations

import re

from . import client
from .redact import redact

TIERS = {
    "open": "any model, cheapest first",
    "standard": "vetted providers only",
    "restricted": "first-party frontier models only",
}

_RESTRICTED_PATHS = re.compile(
    r"(^|[\\/])(\.env[\w.-]*|secrets?[\\/]|.*\.enc\.ya?ml|.*sops.*|.*\.pem|.*\.key|id_\w+|"
    r"ansible[\\/].*vars.*|argocd-apps[\\/]|.*vault.*|.*credentials.*)",
    re.IGNORECASE,
)

P_RESTRICTED_NEGLIGIBLE = 0.05
P_OTHER_MAX = 0.2

QUESTION = client.choice(
    "Which data-sensitivity tier do the `task` and the `files` it will touch fall into?",
    {
        "open": "Public docs, open-source dependencies, generic questions with no private code or data.",
        "standard": "Ordinary private application code and non-secret configuration.",
        "restricted": "Secrets, credentials, .env files, infrastructure config, network topology, personal data.",
        "other": "Cannot tell from the given information.",
    },
)


def classify(
    task: str,
    files: list[str] | None = None,
    *,
    timeout: float = 10.0,
    min_confidence: float = 0.6,
) -> dict:
    file_list = list(files or [])
    hits = [f for f in file_list if _RESTRICTED_PATHS.search(f)]
    if hits:
        return _result("restricted", "rule", {"matched": hits[:10]})
    try:
        answers = client.ask(
            {"task": redact(task)[:8_000], "files": file_list[:200]},
            {"tier": QUESTION},
            timeout=timeout,
        )
    except client.JevError as exc:
        return _result("restricted", "jev-error", {"error": str(exc)})
    answer = answers.get("tier") or {}
    tier = answer.get("choice")
    probabilities = answer.get("probabilities")
    if tier not in TIERS or float(answer.get("confidence", 0.0)) < min_confidence:
        if _private_not_restricted(probabilities, min_confidence):
            return _result("standard", "jev-open-or-standard", {"probabilities": probabilities})
        return _result("restricted", "jev-uncertain", {"probabilities": probabilities})
    return _result(tier, "jev", {"probabilities": probabilities})


def _private_not_restricted(probs: object, min_confidence: float) -> bool:
    if not isinstance(probs, dict):
        return False
    p = {k: float(v) for k, v in probs.items() if isinstance(v, (int, float))}
    return (
        "restricted" in p
        and p["restricted"] < P_RESTRICTED_NEGLIGIBLE
        and p.get("other", 1.0) < P_OTHER_MAX
        and p.get("open", 0.0) + p.get("standard", 0.0) >= min_confidence
    )


def _result(tier: str, source: str, extra: dict) -> dict:
    return {"tier": tier, "eligible": TIERS[tier], "source": source, **extra}
