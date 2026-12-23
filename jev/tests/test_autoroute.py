import json
import subprocess

import pytest

from jev_gate import autoroute, model_route

IMPLEMENT = {"role": {"probabilities": {"implement": 0.9, "design": 0.1}},
             "criticality": {"probabilities": {"limited": 0.8, "material": 0.2}}}
ANSWER = {"role": {"probabilities": {"answer": 0.9, "design": 0.1}},
          "criticality": {"probabilities": {"trivial": 0.9, "limited": 0.1}}}


def _answers(role_crit):
    def reply(body):
        questions = body.get("questions", {})
        if "role" in questions:
            return role_crit
        return {name: {"type": "choice", "choice": "standard", "confidence": 0.9,
                       "probabilities": {"open": 0.1, "standard": 0.9, "restricted": 0.0}}
                for name in questions}
    return reply


@pytest.fixture()
def t3(monkeypatch, tmp_path):
    monkeypatch.setenv("T3CODE_THREAD_ID", "0b6f6a1e-1111-2222-3333-444455556666")
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    monkeypatch.delenv("JEV_DELEGATED", raising=False)
    monkeypatch.setenv("JEV_AUTOROUTE_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("JEV_AUTOROUTE_CONFIG", str(tmp_path / "auto-route.json"))
    monkeypatch.setenv("JEV_QUOTA_CACHE", str(tmp_path / "no-quotas.json"))
    monkeypatch.setenv("JEV_USAGE_LOG", str(tmp_path / "usage.jsonl"))
    return tmp_path


def _prompt(text, session="s1"):
    return autoroute.run_prompt({"prompt": text, "session_id": session}, "claude", 2.0)


def _delegate(target, session="s1"):
    return autoroute.run_delegate({"session_id": session, "tool_name": "mcp__t3-code__delegate_task",
                                   "tool_input": {"task": "x", "target": target}}, "claude")


def test_paths_in_ignores_urls():
    found = model_route.paths_in("fix jev/register_hooks.py, see https://x.io/a/b and parser.py")
    assert found == ["jev/register_hooks.py", "parser.py"]


def test_inactive_outside_t3_and_in_delegated_threads(monkeypatch, t3):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    assert not autoroute.active()
    monkeypatch.setenv("T3CODE_THREAD_ID", "thread:delegated-task:abc")
    assert not autoroute.active()
    monkeypatch.setenv("T3CODE_THREAD_ID", "abc")
    (t3 / "auto-route.json").write_text(json.dumps({"enabled": False}))
    assert not autoroute.active()


def _fake_hc(monkeypatch, reply):
    """Answer `hc get <tid> --json` with `reply(tid)`; return the list of calls made."""
    calls = []

    def run(argv, **kwargs):
        assert argv[1:] == ["get", argv[2], "--json"] and kwargs["timeout"] and kwargs["check"]
        calls.append(argv[2])
        out = reply(argv[2])
        return subprocess.CompletedProcess(argv, 0, out if isinstance(out, str) else json.dumps(out))

    monkeypatch.setattr(autoroute.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("tid, record, routed", [
    ("t7", {"parent": None}, True),
    ("t1b", {"parent": None}, True),  # letters start at the 20th terminal, not at children
    ("t7", {}, True),
    ("t7", {"parent": "t1"}, False),
    ("t7", {"parent": "desktop/t3"}, False),
])
def test_herdr_routes_only_terminals_without_a_parent(monkeypatch, t3, tid, record, routed):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    monkeypatch.setenv("HC_TERMINAL_ID", tid)
    _fake_hc(monkeypatch, lambda asked: {"address": asked, **record})
    assert autoroute.active() is routed


@pytest.mark.parametrize("failure", [
    FileNotFoundError("hc"),
    subprocess.TimeoutExpired("hc", 1),
    subprocess.CalledProcessError(1, "hc"),
    "not json",
    [],
    {"error": "not_found"},
])
def test_herdr_does_not_route_when_hc_cannot_answer(monkeypatch, t3, failure):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    monkeypatch.setenv("HC_TERMINAL_ID", "t7")

    def reply(_tid):
        if isinstance(failure, BaseException):
            raise failure
        return failure

    _fake_hc(monkeypatch, reply)
    assert not autoroute.active()


def test_herdr_is_not_asked_for_t3_threads_or_delegated_workers(monkeypatch, t3):
    monkeypatch.setenv("HC_TERMINAL_ID", "t7")
    calls = _fake_hc(monkeypatch, lambda asked: {"address": asked})
    assert autoroute.active()
    monkeypatch.delenv("T3CODE_THREAD_ID")
    monkeypatch.setenv("JEV_DELEGATED", "1")
    assert not autoroute.active()
    assert calls == []


def test_herdr_top_level_prompt_delegates_with_hc(fake_jev, monkeypatch, t3):
    monkeypatch.delenv("T3CODE_THREAD_ID")
    monkeypatch.setenv("HC_TERMINAL_ID", "t1b")
    _fake_hc(monkeypatch, lambda asked: {"address": asked, "parent": None})
    fake_jev.answers = _answers(IMPLEMENT)
    text = _prompt("add a CSV export to the report helper")["hookSpecificOutput"]["additionalContext"]
    assert "hc run --bg" in text


def test_prompt_routes_and_delegate_enforces(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    out = _prompt("add a CSV export to the report helper")
    text = out["hookSpecificOutput"]["additionalContext"]
    assert "role=implement" in text and "opencode" in text
    assert _delegate(model_route.DEEPSEEK[1]) is None
    assert _delegate(model_route.GPT[1]) is None  # the reviewer
    denied = _delegate(model_route.CLAUDE[3])
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "deepseek" in denied["hookSpecificOutput"]["permissionDecisionReason"]


def test_missing_target_is_denied_for_delegated_roles(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    assert _delegate(None)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_short_follow_up_carries_the_previous_route(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    fake_jev.answers = _answers(ANSWER)
    out = _prompt("ok, do it")
    text = out["hookSpecificOutput"]["additionalContext"]
    assert "Reply directly" in text and "earlier task" in text and "deepseek" in text
    assert _delegate(model_route.CLAUDE[3])["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_answer_without_history_injects_reply_directly(fake_jev, t3):
    fake_jev.answers = _answers(ANSWER)
    out = _prompt("why is this hook on?")
    assert "Reply directly" in out["hookSpecificOutput"]["additionalContext"]
    assert _delegate(model_route.CLAUDE[3]) is None


def test_override_lifts_routing_but_not_restricted(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    assert _prompt("zrób to na opusie, bez routingu") is None
    assert _delegate(model_route.CLAUDE[3]) is None
    autoroute.save_state("s1", {"override": True, "sensitivity": "restricted"})
    assert _delegate(model_route.DEEPSEEK[1])["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_restricted_prompt_never_goes_to_opencode(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    out = _prompt("rotate the token in ~/.config/app/.env and fix vault policy")
    text = out["hookSpecificOutput"]["additionalContext"]
    assert "sensitivity=restricted" in text and "opencode" not in text.split("Restricted")[0]
    assert _delegate(model_route.DEEPSEEK[1])["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert _delegate(model_route.IMPLEMENT_RESTRICTED[1]) is None  # Haiku is first-party
    assert _delegate(model_route.GPT[1])["hookSpecificOutput"]["permissionDecision"] == "deny"  # Luna


def test_dead_jev_fails_safe(dead_jev, t3):
    out = _prompt("add a CSV export")
    text = out["hookSpecificOutput"]["additionalContext"]
    assert "role=design" in text and "sensitivity=restricted" in text
    assert _delegate(model_route.CLAUDE[1]) is None  # design is not enforced


def test_slash_commands_and_no_state_are_ignored(fake_jev, t3):
    assert _prompt("/auto-route") is None
    assert _delegate(model_route.CLAUDE[3], session="never-seen") is None


def test_main_json_tolerates_garbage(t3):
    assert autoroute.main_json("not json", "prompt", "claude", 1.0) == ""


def test_follow_up_sensitivity_sees_the_previous_task(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    _prompt("ta, rób")
    tier_requests = [r["body"] for r in fake_jev.requests if "tier" in r["body"].get("questions", {})]
    assert "add a CSV export" in json.dumps(tier_requests[-1]["state"])


def _edit(session="s1"):
    autoroute.run_edit({"session_id": session, "tool_name": "Edit"})


def _stop(session="s1", active=False):
    return autoroute.run_stop({"session_id": session, "stop_hook_active": active}, "claude")


def test_stop_nudges_once_when_delegated_work_was_done_inline(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    assert _stop() is None  # no edits yet: maybe a clarifying question
    _edit()
    _edit()
    out = _stop()
    assert out["decision"] == "block" and "2 edits" in out["reason"] and "deepseek" in out["reason"]
    assert _stop() is None  # once per prompt


def test_stop_allows_after_delegation_or_when_already_continuing(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    _edit()
    assert _stop(active=True) is None
    assert _delegate(model_route.DEEPSEEK[1]) is None
    assert _stop() is None


def test_stop_ignores_answers_carried_routes_and_overrides(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    fake_jev.answers = _answers(ANSWER)
    _prompt("why that format?")  # carried route, but this prompt is an answer
    _edit()
    assert _stop() is None
    _prompt("bez routingu, just fix it")
    _edit()
    assert _stop() is None


def test_main_json_dispatches_stop(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    autoroute.main_json(json.dumps({"session_id": "s1"}), "edit", "claude", 2.0)
    assert json.loads(autoroute.main_json(json.dumps({"session_id": "s1"}), "stop", "claude", 2.0))["decision"] == "block"


def test_routing_never_picks_astra_or_fable():
    tables = [model_route.CLAUDE, model_route.GPT, model_route.DEEPSEEK, model_route.IMPLEMENT_RESTRICTED,
              model_route.CLAUDE_RESTRICTED, model_route.GPT_RESTRICTED]
    assert not any(model_route.needs_confirmation(t) for table in tables for t in table)
    assert model_route.GPT[3]["model"] == "gpt-6.1-sol"


@pytest.mark.parametrize("model", ["gpt-6-astra", "claude-fable-5-1", "fable"])
def test_strongest_models_always_ask(fake_jev, t3, model):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("bez routingu: refactor the parser")
    out = _delegate({"providerInstanceId": "codex", "model": model})
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask"
    # Also with routing switched off and for the native Agent tool.
    (t3 / "auto-route.json").write_text(json.dumps({"enabled": False}))
    out = autoroute.run_delegate({"session_id": "s1", "tool_name": "Agent",
                                  "tool_input": {"prompt": "x", "model": model}}, "claude")
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask"


DESIGN_MATERIAL = {"role": {"probabilities": {"design": 0.9, "implement": 0.1}},
                   "criticality": {"probabilities": {"material": 0.9, "limited": 0.1}}}
RESEARCH = {"role": {"probabilities": {"research": 0.9, "design": 0.1}},
            "criticality": {"probabilities": {"limited": 0.9, "trivial": 0.1}}}


def _agent(model=None, session="s1", **extra):
    tool_input = {"prompt": "x", **extra}
    if model:
        tool_input["model"] = model
    return autoroute.run_delegate({"session_id": session, "tool_name": "Agent",
                                   "tool_input": tool_input}, "claude")


def test_agent_tool_above_routed_tier_is_denied(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)  # implement, limited -> T1
    _prompt("add a CSV export")
    for model in ("sonnet", "opus", "claude-opus-5-5"):
        out = _agent(model)
        assert out["hookSpecificOutput"]["permissionDecision"] == "deny", model
        assert "T1" in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert _agent("haiku") is None
    assert _agent() is None  # unset model -> default subagent model (Haiku)


def test_agent_tool_within_routed_tier_is_allowed(fake_jev, t3):
    fake_jev.answers = _answers(DESIGN_MATERIAL)  # design, material -> T3
    _prompt("propose a schema for structured outputs")
    assert _agent("sonnet") is None
    assert _agent("opus") is None


def test_agent_tool_after_answer_allows_haiku_only(fake_jev, t3):
    fake_jev.answers = _answers(ANSWER)
    _prompt("why is this hook on?")
    assert _agent("haiku") is None
    assert _agent("sonnet")["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_agent_tool_cap_lifted_by_override_and_fork(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("bez routingu: add a CSV export")
    assert _agent("opus") is None
    _prompt("add a CSV export", session="s2")
    assert _agent(None, session="s2", subagent_type="fork") is None


def test_agent_tool_is_logged(fake_jev, t3, monkeypatch):
    events = []
    monkeypatch.setattr(autoroute.decision_log, "record", lambda kind, **kw: events.append((kind, kw)))
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export")
    _agent("opus")
    _agent("haiku")
    agent_events = [kw for kind, kw in events if kind == "autoroute-agent"]
    assert [e["allowed"] for e in agent_events] == [False, True]
    assert agent_events[0]["model"] == "opus" and agent_events[0]["cap"] == 1


def test_agent_tool_is_logged_when_routing_inactive(fake_jev, t3, monkeypatch):
    events = []
    monkeypatch.setattr(autoroute.decision_log, "record", lambda kind, **kw: events.append((kind, kw)))
    monkeypatch.delenv("T3CODE_THREAD_ID")
    assert _agent("opus") is None
    assert [kw["active"] for kind, kw in events if kind == "autoroute-agent"] == [False]


def test_research_goes_cross_vendor(fake_jev, t3):
    fake_jev.answers = _answers(RESEARCH)
    out = _prompt("what changed in pydantic 3?")
    state = autoroute.load_state("s1")
    assert state["role"] == "research"
    assert state["target"]["providerInstanceId"] == "codex"
    assert state["tier"] == 2
    assert "research" in json.dumps(out)


def test_research_plan_tiers():
    assert model_route.plan("research", 0, False)["target"] == model_route.GPT[1]
    assert model_route.plan("research", 2, False)["target"] == model_route.GPT[2]
    assert model_route.plan("research", 3, False)["target"] == model_route.GPT[3]
    # Restricted research never goes to Luna.
    assert model_route.plan("research", 0, True)["target"] == model_route.GPT[2]
    # Burning GPT quota swaps to Claude at the same tier.
    swapped = model_route.plan("research", 2, False, {"codex": {"level": 3}})
    assert swapped["target"]["providerInstanceId"] == "claudeAgent"


def test_agent_tier_parsing():
    assert model_route.agent_tier("haiku") == 1
    assert model_route.agent_tier("claude-sonnet-5-5") == 2
    assert model_route.agent_tier("opus") == 3
    assert model_route.agent_tier("fable") == 4
    assert model_route.agent_tier(None) is None
    assert model_route.agent_tier("something-else") is None


@pytest.mark.parametrize("tool_name,tool_input", [
    ("mcp__t3-code__delegate_task", {"target": {"providerInstanceId": "codex", "model": "gpt-6.1-sol",
                                                "options": {"reasoningEffort": "xhigh"}}}),
    ("mcp__t3-code__delegate_task", {"target": {"providerInstanceId": "claudeAgent", "model": "claude-opus-5-5",
                                                "options": {"effort": "max"}}}),
    ("mcp__t3-code__delegate_task", {"target": {"providerInstanceId": "opencode", "model": "x",
                                                "options": {"variant": "max"}}}),
    ("Agent", {"prompt": "x", "model": "opus", "effort": "xhigh"}),
])
def test_top_efforts_always_ask(fake_jev, t3, tool_name, tool_input):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("bez routingu: refactor the parser")
    out = autoroute.run_delegate({"session_id": "s1", "tool_name": tool_name, "tool_input": tool_input}, "claude")
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_routing_never_picks_top_efforts():
    tables = [model_route.CLAUDE, model_route.GPT, model_route.DEEPSEEK, model_route.IMPLEMENT_RESTRICTED]
    assert not any(model_route.confirmation_reason(t) for table in tables for t in table)


def test_clearly_mechanical_goes_to_pi_borderline_to_implement():
    threshold = model_route.P_MECHANICAL_PI
    assert model_route.pick_role({"mechanical": threshold, "implement": 1 - threshold}) == ("mechanical", None)
    role, reason = model_route.pick_role({"mechanical": threshold - 0.01, "implement": 1.01 - threshold})
    assert role == "implement" and reason
    assert model_route.targets("mechanical", 0, restricted=False)[0] == model_route.PI
    assert model_route.targets("mechanical", 0, restricted=True)[0] == model_route.CLAUDE[1]


def test_escalation_target_is_allowed_and_announced(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    text = _prompt("add a CSV export")["hookSpecificOutput"]["additionalContext"]
    assert "retry once one tier up" in text
    assert _delegate(model_route.DEEPSEEK[2]) is None  # flash high, the escalation of flash low
    assert _delegate(model_route.GPT[3])["hookSpecificOutput"]["permissionDecision"] == "deny"


def _codex_delegate(target, session="s1"):
    # Payload shape captured from codex 0.165 PreToolUse (MCP tool name is mcp__<server>__<tool>).
    return autoroute.run_delegate({"session_id": session, "turn_id": "t1", "hook_event_name": "PreToolUse",
                                   "model": "gpt-6.1-sol", "permission_mode": "bypassPermissions",
                                   "tool_name": "mcp__t3-code__delegate_task", "tool_use_id": "exec-1",
                                   "tool_input": {"task": "x", "target": target}}, "codex")


def test_codex_delegate_allowed_and_denied(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    autoroute.run_prompt({"prompt": "add a CSV export to the report helper", "session_id": "s1"}, "codex", 2.0)
    assert _codex_delegate(model_route.DEEPSEEK[1]) is None
    denied = _codex_delegate(model_route.CLAUDE[3])
    out = denied["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse" and out["permissionDecision"] == "deny"
    assert "deepseek" in out["permissionDecisionReason"]


def test_codex_ignores_other_mcp_tools(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    autoroute.run_prompt({"prompt": "add a CSV export to the report helper", "session_id": "s1"}, "codex", 2.0)
    other = {"session_id": "s1", "tool_name": "mcp__graft__graft_find_code", "tool_input": {}}
    assert autoroute.run_delegate(other, "codex") is None


def test_t3_pace_reaches_routing_and_delegate_gate(fake_jev, t3, monkeypatch):
    from datetime import datetime, timedelta, timezone

    fake_jev.answers = _answers({
        'role': {'probabilities': {'review': .9, 'design': .1}},
        'criticality': {'probabilities': {'material': .9, 'limited': .1}},
    })
    now = datetime.now(timezone.utc)
    cache = t3 / 't3-provider-cache'
    cache.mkdir()
    for name, used in [('codex', 75), ('claudeAgent', 15)]:
        window_id = 'primary' if name == 'codex' else 'five_hour'
        provider = {'instanceId': name, 'driver': name, 'enabled': True,
                    'usageLimits': {'checkedAt': now.isoformat(), 'windows': [{
                        'id': window_id, 'kind': 'session', 'usedPercent': used,
                        'windowDurationMins': 300,
                        'resetsAt': (now + timedelta(minutes=150)).isoformat(),
                    }]}}
        (cache / f'{name}.json').write_text(json.dumps(provider))
    monkeypatch.setenv('JEV_T3_PROVIDER_CACHE', str(cache))
    result = _prompt('Review this implementation')
    context = result['hookSpecificOutput']['additionalContext']
    assert 'codex=ahead' in context and 'claudeAgent=under' in context
    assert 'claude-sonnet' in context
    assert _delegate(model_route.CLAUDE[2]) is None
    assert _delegate(model_route.GPT[2]) is None  # same-tier capacity fallback
    assert _delegate(model_route.DEEPSEEK[1])['hookSpecificOutput']['permissionDecision'] == 'deny'



def test_decision_log_records_complexity_and_target(fake_jev, t3):
    fake_jev.answers = _answers(IMPLEMENT)
    _prompt("add a CSV export to the report helper")
    from jev_gate import decision_log
    rows = [json.loads(line) for line in decision_log.LOG_PATH.read_text().splitlines()]
    row = next(r for r in rows if r["event"] == "autoroute")
    assert row["criticality"] == "limited"
    assert row["provider"] and row["target"]
    assert "criticality" in row["probabilities"]
    assert "pace" in row and "used" in row


def test_gemini_takes_research_overflow_only_when_its_quota_is_known():
    burning = {"codex": {"level": 3}}
    # Unknown Gemini quota is never treated as headroom.
    assert model_route.plan("research", 2, False, burning)["target"]["providerInstanceId"] == "claudeAgent"
    known = {**burning, "antigravity": {"level": 0, "source": "agy"}}
    plan = model_route.plan("research", 2, False, known)
    assert plan["target"] == model_route.GEMINI[2]
    assert plan["fallback"]["providerInstanceId"] == "claudeAgent"
    # A burning Gemini quota is no headroom either.
    hot = {**burning, "antigravity": {"level": 3, "source": "agy"}}
    assert model_route.plan("research", 2, False, hot)["target"]["providerInstanceId"] == "claudeAgent"


def test_restricted_work_never_goes_to_gemini():
    pressures = {"codex": {"level": 3}, "antigravity": {"level": 0, "source": "agy"}}
    for role in ("research", "review", "implement", "design", "mechanical"):
        plan = model_route.plan(role, 2, True, pressures)
        for key in ("target", "fallback", "review", "escalate"):
            assert (plan.get(key) or {}).get("providerInstanceId") != "antigravity", (role, key)
    assert model_route.violates_restricted(model_route.GEMINI[1])


def test_implement_reviewer_is_another_vendor_with_gemini_known():
    pressures = {"antigravity": {"level": 0, "source": "agy"}}
    for level in (0, 1, 2, 3):
        plan = model_route.plan("implement", level, False, pressures)
        if plan.get("review"):
            assert (model_route.VENDORS.get(plan["review"]["providerInstanceId"])
                    != model_route.VENDORS.get(plan["target"]["providerInstanceId"]))


def test_gemini_xhigh_needs_confirmation():
    assert model_route.confirmation_reason({"providerInstanceId": "antigravity",
                                            "model": "gemini-4-neon-xhigh"})
    assert model_route.confirmation_reason(model_route.GEMINI[3]) is None
