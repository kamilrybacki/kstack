"""Model + combined task routing powered by Jev (batched into a single Jev request)."""

from __future__ import annotations

import re
import shlex
from concurrent.futures import ThreadPoolExecutor

from . import client, host_route, sensitivity
from .redact import redact

FIELD_CHARS = 1500
QUANTILE = 0.5
P_MAX = 0.5
P_OTHER_UNSURE = 0.5
P_MECHANICAL_PI = 0.7
EFFORTS = ["low", "medium", "high", "max"]
LEVELS = ["trivial", "limited", "material", "critical"]
ROLES = ["answer", "design", "research", "implement", "review", "mechanical"]
UNSURE_ROLE, UNSURE_EFFORT = "design", 1
MAX_BUDGET_DROP = 2
BUDGET_FLOOR = {"design": 2}

MODEL_QUESTIONS = {
    "role": client.choice(
        "Which kind of work produces the requested deliverable? Judge the deliverable, not the "
        "topic. A task that asks to build or change code from a clear goal is implement even if "
        "some local decisions are needed; it is design only when the approach itself is still open.",
        {
            "answer": "A conversational reply with no artifact: a question about facts or status, "
                      "a quick explanation, a yes/no, an acknowledgement or a short follow-up choice.",
            "design": "Decide how something should be done or explain it in depth: plan, decompose, "
                      "choose an architecture, propose a technical solution, write docs.",
            "research": "Find facts and report them, with no plan, design or code change: "
                        "look up docs or APIs, compare libraries or tools, investigate the "
                        "cause of a failure, summarise sources. Example: what changed in "
                        "pydantic 3; why does this test fail only in CI.",

            "implement": "Write, change, fix, refactor or test code or config whose goal and approach are known.",
            "review": "Critically check an existing change, patch, plan or artifact for bugs, security and design flaws.",
            "mechanical": "Apply a fully specified, repetitive transformation with no design choice "
                          "(rename a symbol everywhere, sort imports, bump a version, reformat).",
            "other": "The deliverable cannot be identified from the description.",
        },
    ),
    "criticality": client.choice(
        "How costly would an incorrect result be once it is used, after normal tests and review? "
        "Judge impact and reversibility, not difficulty or length. Choose the highest level that applies.",
        {
            "trivial": "Throwaway or cosmetic; a mistake is obvious and costs nothing.",
            "limited": "Caught by tests or the user and reverted easily; no users affected.",
            "material": "Could break a feature, workflow or other people's work, but recovery is bounded.",
            "critical": "Could expose secrets, bypass authorization, lose durable data, move money, or cause a broad outage.",
            "other": "Intended use is too unclear to judge the impact.",
        },
    ),
}


def _codex(model: str, effort: str) -> dict:
    return {"provider": "codex", "template": "codex", "model": model, "effort": effort}


def _claude(model: str, effort: str) -> dict:
    return {"provider": "claude", "template": "claude", "model": model, "effort": effort}


def _opencode(model: str, variant: str) -> dict:
    return {"provider": "opencode", "template": "opencode", "model": model, "variant": variant}


PI = {"provider": "pi", "template": "pi", "model": "jev/free"}
CLAUDE = [
    None,
    _claude("claude-haiku-5-5", "medium"),
    _claude("claude-sonnet-5-5", "medium"),
    _claude("claude-opus-5-5", "high"),
]
GPT = [
    None,
    _codex("gpt-6-luna", "medium"),
    _codex("gpt-6.1-terra", "medium"),
    _codex("gpt-6.1-sol", "high"),
]
DEEPSEEK = [
    None,
    _opencode("opencode-go/deepseek-v4.1-flash", "low"),
    _opencode("opencode-go/deepseek-v4.1-flash", "high"),
    GPT[3],
]
CLAUDE_RESTRICTED = CLAUDE
GPT_RESTRICTED = [None, GPT[2], GPT[2], GPT[3]]
IMPLEMENT_RESTRICTED = [None, CLAUDE[1], GPT[2], GPT[3]]
TIER = {"implement": (1, 1, 2, 2), "design": (2, 2, 3, 3), "research": (1, 2, 2, 3), "review": (1, 1, 2, 3)}
REVIEW_TIER = (None, 1, 2, 3)

_URL = re.compile(r"\w+://\S+")
_PATH_TOKEN = re.compile(
    r"(?:~|\.{0,2})?/?(?:[\w.@-]+/)+[\w.@-]+|[\w-]+\.(?:py|ts|tsx|js|go|rs|ya?ml|json|toml|md|sh|tf|env\w*)\b"
)


def paths_in(text: str, limit: int = 20) -> list[str]:
    found: list[str] = []
    for token in _PATH_TOKEN.findall(_URL.sub(" ", text)):
        if token not in found:
            found.append(token)
    return found[:limit]


def pick_role(probs: dict[str, float]) -> tuple[str, str | None]:
    if not probs or probs.get("other", 0.0) >= P_OTHER_UNSURE:
        return UNSURE_ROLE, "role unclear -> design"
    role = max(ROLES, key=lambda r: probs.get(r, 0.0))
    if role == "mechanical" and probs.get("mechanical", 0.0) < P_MECHANICAL_PI:
        return "implement", "mechanical but not clearly -> implement"
    return role, None


def pick_effort(probs: dict[str, float]) -> tuple[int, str | None]:
    weights = [probs.get(level, 0.0) for level in LEVELS]
    total = sum(weights)
    if total <= 0 or probs.get("other", 0.0) >= P_OTHER_UNSURE:
        return UNSURE_EFFORT, "criticality unclear -> limited"
    cumulative, level = 0.0, 0
    for level, weight in enumerate(weights):
        cumulative += weight / total
        if cumulative >= QUANTILE:
            break
    if level == 3 and probs.get("critical", 0.0) < P_MAX:
        return 2, "max capped: P(critical) < 0.5"
    return level, None


def _ladder(family: str, restricted: bool) -> list:
    if family == "claude":
        return CLAUDE_RESTRICTED if restricted else CLAUDE
    if family == "gpt":
        return GPT_RESTRICTED if restricted else GPT
    return IMPLEMENT_RESTRICTED if restricted else DEEPSEEK


def _other_family(target: dict | None) -> str:
    return "claude" if (target or {}).get("provider") == "codex" else "gpt"


def _budget_level(budget_pressure: dict[str, int], target: dict | None) -> int:
    if not target:
        return 0
    prov = target.get("provider", "")
    # Accept either "claude" or "claudeAgent", "codex", "opencode" / "opencode-go".
    if prov == "claude":
        return max(int(budget_pressure.get("claude", 0)), int(budget_pressure.get("claudeAgent", 0)))
    if prov == "opencode":
        return max(int(budget_pressure.get("opencode", 0)), int(budget_pressure.get("opencode-go", 0)))
    return int(budget_pressure.get(prov, 0))


def _apply_budget_tier(tier: int, level: int, pressure: int, floor: int = 1) -> tuple[int, str | None]:
    lowered = max(min(floor, tier), tier - min(pressure, MAX_BUDGET_DROP))
    if level == 3 or lowered == tier:
        return tier, None
    return lowered, f"budget pressure {pressure} -> T{tier} lowered to T{lowered}"


def plan_models(
    role: str,
    level: int,
    restricted: bool,
    budget_pressure: dict[str, int] | None = None,
) -> dict:
    pressures = budget_pressure or {}
    empty = {
        "target": None,
        "fallback": None,
        "review": None,
        "escalate": None,
        "tier": 0,
        "review_tier": 0,
        "reasons": [],
    }
    if role == "answer":
        return empty
    if role == "mechanical":
        if restricted:
            return {**empty, "target": CLAUDE[1], "fallback": GPT_RESTRICTED[1], "escalate": CLAUDE[2], "tier": 1}
        return {**empty, "target": PI, "fallback": CLAUDE[1], "escalate": CLAUDE[2], "tier": 1}

    family = {"design": "claude", "research": "gpt", "review": "gpt"}.get(role, "implement")
    ladder = _ladder(family, restricted)
    tier, reasons = TIER[role][level], []

    if _budget_level(pressures, ladder[tier]) >= 3:
        other = _ladder(_other_family(ladder[tier]) if family != "implement" else "claude", restricted)
        if _budget_level(pressures, other[tier]) < 3:
            reasons.append(f"{ladder[tier]['provider']} quota burning -> switched vendor")
            ladder = other

    unlowered = tier
    tier, reason = _apply_budget_tier(
        tier, level, _budget_level(pressures, ladder[tier]), BUDGET_FLOOR.get(role, 1)
    )
    if reason:
        reasons.append(reason)
    target = ladder[tier]

    if tier != unlowered and _budget_level(pressures, target) >= 3:
        alt = _ladder(_other_family(target), restricted)[tier]
        if _budget_level(pressures, alt) < 3:
            target = alt
            reasons.append(f"lowered rung burning -> {alt['provider']}")
        else:
            tier, target = unlowered, ladder[unlowered]
            reasons.append("lowered rung burning -> tier kept")

    fallback = _ladder(_other_family(target), restricted)[tier]
    escalate = ladder[tier + 1] if tier < 3 else None

    review, review_tier = None, 0
    if role == "implement" and REVIEW_TIER[level]:
        reviewers = _ladder(_other_family(target), restricted)
        base = REVIEW_TIER[level]
        review_tier, r_reason = _apply_budget_tier(base, level, _budget_level(pressures, reviewers[base]))
        if r_reason:
            reasons.append(f"review: {r_reason}")
        review = reviewers[review_tier]

    return {
        "target": target,
        "fallback": fallback,
        "review": review,
        "escalate": escalate,
        "tier": tier,
        "review_tier": review_tier,
        "reasons": reasons,
    }


def _extract_probs(answers: dict, keys: tuple[str, ...]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for name in keys:
        ans = answers.get(name)
        probs = ans.get("probabilities") if isinstance(ans, dict) else None
        if isinstance(probs, dict):
            out[name] = {k: float(v) for k, v in probs.items() if isinstance(v, (int, float))}
    return out


def choose_model(
    task: str,
    files: list[str] | None = None,
    *,
    deliverable: str = "unknown",
    scope: str = "unknown",
    history: str = "none",
    budget_pressure: dict[str, int] | None = None,
    timeout: float = 15.0,
) -> dict:
    clean_task = redact(task)[:FIELD_CHARS]
    file_list = list(files or []) or paths_in(f"{clean_task}\n{history}")
    state = {
        "task": clean_task,
        "deliverable": redact(deliverable)[:FIELD_CHARS],
        "scope": redact(scope)[:FIELD_CHARS],
        "history": redact(history)[:FIELD_CHARS],
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        jev_fut = pool.submit(_safe_ask, state, MODEL_QUESTIONS, timeout)
        sens_task = clean_task if history == "none" else f"{clean_task}\n{state['history']}"
        sens_fut = pool.submit(sensitivity.classify, sens_task, file_list[:20], timeout=timeout)
        answers, tier_info = jev_fut.result(), sens_fut.result()

    probs = _extract_probs(answers, ("role", "criticality"))
    return _assemble_model_decision(probs, tier_info, budget_pressure)


def route_task(
    task: str,
    files: list[str] | None = None,
    *,
    current_host: str = "laptop",
    deliverable: str = "unknown",
    scope: str = "unknown",
    history: str = "none",
    budget_pressure: dict[str, int] | None = None,
    timeout: float = 15.0,
) -> dict:
    """Single batched Jev call deciding model (role + criticality), execution host, and sensitivity."""
    clean_task = redact(task)[:FIELD_CHARS]
    file_list = list(files or []) or paths_in(f"{clean_task}\n{history}")
    host_rule = host_route.detect_rule(clean_task, file_list)

    questions = dict(MODEL_QUESTIONS)
    if not host_rule:
        questions["host"] = host_route.host_question()

    state = {
        "task": clean_task,
        "files": file_list[:50],
        "current_host": current_host,
        "deliverable": redact(deliverable)[:FIELD_CHARS],
        "scope": redact(scope)[:FIELD_CHARS],
        "history": redact(history)[:FIELD_CHARS],
    }
    with ThreadPoolExecutor(max_workers=2) as pool:
        jev_fut = pool.submit(_safe_ask, state, questions, timeout)
        sens_task = clean_task if history == "none" else f"{clean_task}\n{state['history']}"
        sens_fut = pool.submit(sensitivity.classify, sens_task, file_list[:20], timeout=timeout)
        answers, tier_info = jev_fut.result(), sens_fut.result()

    probs = _extract_probs(answers, ("role", "criticality", "host"))
    decision = _assemble_model_decision(probs, tier_info, budget_pressure)

    if host_rule:
        host_decision = host_route.format_result(
            host_rule[0], current_host=current_host, source="rule", reason=host_rule[1]
        )
    else:
        picked_host, host_reason = host_route.pick_host(probs.get("host", {}), host_route.main_host())
        host_decision = host_route.format_result(
            picked_host,
            current_host=current_host,
            source="jev" if probs.get("host") else "jev-error",
            reason=host_reason,
            probabilities=probs.get("host"),
        )

    decision["host"] = host_decision["host"]
    decision["host_routing"] = host_decision
    target = decision.get("target")
    argv = agent_argv(target)
    decision["herdr_command"] = (
        f"{host_decision['hc_prefix']} {target.get('template', 'claude')}" if target else None
    )
    decision["agent_argv"] = argv
    decision["herdr_command_routed"] = f"{host_decision['hc_prefix']} -- {shlex.join(argv)}" if argv else None
    return decision


# Effort values each CLI accepts, lowest to highest. Out-of-range values clamp to the nearest end.
_EFFORT_SCALE = {
    "claude": ["low", "medium", "high", "xhigh", "max"],
    "codex": ["minimal", "low", "medium", "high", "xhigh"],
    "pi": ["off", "minimal", "low", "medium", "high", "xhigh", "max"],
}
_LOWEST = ("minimal", "off")


def _clamp_effort(provider: str, effort: str) -> str:
    scale = _EFFORT_SCALE[provider]
    if effort in scale:
        return effort
    return scale[0] if effort in _LOWEST else scale[-1]


def agent_argv(target: dict | None) -> list[str] | None:
    """CLI argv that runs the target's agent with its routed model and effort.

    hc templates do not forward arguments, so a routed model or effort only takes effect when this
    argv follows `hc run ... --`. That raw launch skips the template's env setup (PATH, MCP token)
    and its preamble: the caller must supply both. `herdr_command` keeps the template launch.
    opencode has no variant flag, so the variant is dropped. None when there is nothing to pass.
    """
    if not target:
        return None
    provider, model = target.get("provider"), target.get("model")
    effort = target.get("effort") or target.get("variant")
    if provider not in ("claude", "codex", "opencode", "pi") or not (model or effort):
        return None
    flags: list[str] = []
    if provider == "claude":
        flags += ["--model", model] if model else []
        flags += ["--effort", _clamp_effort(provider, effort)] if effort else []
    elif provider == "codex":
        flags += ["-m", model] if model else []
        flags += ["-c", f'model_reasoning_effort="{_clamp_effort(provider, effort)}"'] if effort else []
    elif provider == "opencode":
        flags += ["-m", model] if model else []
    else:
        flags += ["--model", model] if model else []
        flags += ["--thinking", _clamp_effort(provider, effort)] if target.get("effort") else []
    return [provider, *flags] if flags else None


def _safe_ask(state: dict, questions: dict, timeout: float) -> dict:
    try:
        return client.ask(state, questions, timeout=timeout)
    except client.JevError:
        return {}


def _assemble_model_decision(
    probs: dict[str, dict[str, float]],
    tier_info: dict,
    budget_pressure: dict[str, int] | None,
) -> dict:
    sens = tier_info.get("tier", "restricted")
    restricted = sens == "restricted"
    role, role_reason = pick_role(probs.get("role", {}))
    level, effort_reason = pick_effort(probs.get("criticality", {}))
    reasons = [r for r in (role_reason, effort_reason) if r]
    if restricted and role in ("implement", "mechanical"):
        reasons.append("restricted -> no opencode/Pi/Luna")
    routed = plan_models(role, level, restricted, budget_pressure)
    return {
        "role": role,
        "effort": EFFORTS[level],
        "criticality": LEVELS[level],
        "tier": routed["tier"],
        "review_tier": routed["review_tier"],
        "sensitivity": sens,
        "sensitivity_source": tier_info.get("source"),
        "target": routed["target"],
        "fallback": routed["fallback"],
        "review": routed["review"],
        "escalate": routed["escalate"],
        "budget": budget_pressure or {},
        "reasons": reasons + routed["reasons"],
        "probabilities": {q: {k: round(v, 2) for k, v in p.items()} for q, p in probs.items()},
    }
