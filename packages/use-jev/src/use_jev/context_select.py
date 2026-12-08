"""Conditional context fragment selection using batched Jev `noul` probabilities."""

from __future__ import annotations

from . import client
from .redact import redact

DEFAULT_THRESHOLD = 0.65


def select_context(
    prompt: str,
    fragments: list[dict[str, str]],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    timeout: float = 10.0,
) -> dict:
    """Evaluate `fragments` (`[{id, when, content?}]`) against `prompt` in one batched Jev request."""
    if not fragments:
        return {"selected": [], "scores": {}}

    questions: dict[str, dict] = {}
    by_id: dict[str, dict[str, str]] = {}
    for idx, frag in enumerate(fragments[:50]):
        fid = str(frag.get("id") or f"f{idx}")
        when = str(frag.get("when") or "").strip()
        if not when:
            continue
        by_id[fid] = frag
        questions[fid] = client.noul(f"Does this condition hold for the user's prompt? Condition: {when}")

    if not questions:
        return {"selected": [], "scores": {}}

    try:
        answers = client.ask({"prompt": redact(prompt)[:4_000]}, questions, timeout=timeout)
    except client.JevError as exc:
        return {"selected": [], "scores": {}, "error": str(exc)}

    scores: dict[str, float] = {}
    selected: list[dict] = []
    for fid, frag in by_id.items():
        p = round(client.noul_probability(answers.get(fid)), 3)
        scores[fid] = p
        if p >= threshold:
            entry = {"id": fid, "probability": p}
            if "content" in frag:
                entry["content"] = frag["content"]
            selected.append(entry)

    selected.sort(key=lambda item: item["probability"], reverse=True)
    return {"selected": selected, "scores": scores}
