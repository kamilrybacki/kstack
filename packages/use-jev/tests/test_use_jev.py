from __future__ import annotations

import asyncio

import pytest

from use_jev import context_select, host_route, kstack_config, model_route, redact, sensitivity, server


def test_redact_scrubs_tokens_and_bearer():
    s = "Authorization: Bearer ghp_123456789012345678901234567890123456 API_KEY=supersecret123"
    out = redact.redact(s)
    assert "ghp_" not in out
    assert "supersecret123" not in out
    assert redact.MASK in out


def test_redact_puts_sito_in_front_of_the_patterns(tmp_path, monkeypatch):
    masked = "[secret" + "-1a2b]"
    program = tmp_path / "sito"
    program.write_text(f"#!/bin/sh\nsed 's/kitten-7/{masked}/g'\n")
    program.chmod(0o755)
    monkeypatch.setattr(redact, "_find_sito", lambda: str(program))
    token = "tmx_" + "0123456789abcdef" * 2
    assert redact.redact(f"PASSWORD=kitten-7 {token}") == f"PASSWORD={masked} {redact.MASK}"


def test_everything_written_for_a_route_is_masked(fake_jev, main_host):
    token = "tmx_" + "0123456789abcdef" * 2
    texts = {"deliverable": f"a {token}", "scope": f"b {token}", "history": f"c {token}"}
    model_route.route_task(f"d {token}", **texts)
    model_route.choose_model(f"d {token}", **texts)
    assert len(fake_jev.calls) >= 2
    assert token not in str(fake_jev.calls)


def test_sensitivity_rule_blocks_secrets_paths(fake_jev):
    res = sensitivity.classify("update config", files=["ansible/group_vars/vault.yml"])
    assert res["tier"] == "restricted"
    assert res["source"] == "rule"
    assert fake_jev.calls == []


def test_host_route_without_config_raises_clear_error(fake_jev):
    with pytest.raises(kstack_config.ConfigError, match="KSTACK_MAIN_HOST"):
        host_route.choose_host("Run ansible-playbook site.yml", current_host="laptop")
    assert fake_jev.calls == []


def test_host_route_deterministic_rules(fake_jev, main_host):
    lw = host_route.choose_host("Run ansible-playbook site.yml against k3s nodes", current_host="laptop")
    assert lw["host"] == "main-host"
    assert lw["remote"] is True
    assert lw["hc_prefix"] == "hc run --bg --on main-host"
    assert lw["source"] == "rule"

    win = host_route.choose_host("Install tool via winget and fix PowerShell profile", current_host="laptop")
    assert win["host"] == "laptop"
    assert win["remote"] is False
    assert win["hc_prefix"] == "hc run --bg"
    assert win["source"] == "rule"
    assert fake_jev.calls == []


def test_host_route_nas_mount_goes_to_main_host_but_wsl_drives_do_not(main_host):
    nas = host_route.detect_rule("Sync backups", ["/mnt/nas/code/repo/file.txt"])
    assert nas == ("main-host", nas[1])
    wsl = host_route.detect_rule("Read the file", ["/mnt/c/notes/todo.md"])
    assert wsl is None


def test_host_route_jev_classification(fake_jev, main_host):
    fake_jev.handler = lambda _s, _q: {
        "host": {"probabilities": {"main-host": 0.85, "laptop": 0.05, "either": 0.1, "other": 0.0}}
    }
    res = host_route.choose_host("Check local homelab LAN service latency", current_host="laptop")
    assert res["host"] == "main-host"
    assert res["remote"] is True
    assert res["hc_prefix"] == "hc run --bg --on main-host"

    # When already on main-host, remote is False
    res_local = host_route.choose_host("Check local homelab LAN service latency", current_host="main-host")
    assert res_local["host"] == "main-host"
    assert res_local["remote"] is False
    assert res_local["hc_prefix"] == "hc run --bg"


def test_route_task_batches_model_and_host_and_respects_budget(fake_jev, main_host):
    def reply(_state, questions):
        if "tier" in questions:
            return {"tier": {"choice": "standard", "confidence": 0.92, "probabilities": {"open": 0.1, "standard": 0.88, "restricted": 0.01, "other": 0.01}}}
        return {
            "role": {"probabilities": {"implement": 0.9, "design": 0.1}},
            "criticality": {"probabilities": {"material": 0.8, "limited": 0.2}},
            "host": {"probabilities": {"either": 0.85, "laptop": 0.1, "main-host": 0.05}},
        }

    fake_jev.handler = reply
    res = model_route.route_task(
        "Implement CSV export helper in src/report.py",
        current_host="laptop",
        budget_pressure={"opencode": 3, "claude": 0, "codex": 0},
    )
    assert res["role"] == "implement"
    assert res["host"] == "laptop"
    assert res["target"]["provider"] == "claude"  # switched away from burning opencode
    assert res["herdr_command"] == "hc run --bg claude"


def test_route_task_on_ansible_targets_main_host_and_restricted(fake_jev, main_host):
    def reply(_state, questions):
        if "tier" in questions:
            return {"tier": {"choice": "restricted", "confidence": 0.95, "probabilities": {"restricted": 0.95}}}
        return {
            "role": {"probabilities": {"implement": 0.9, "design": 0.1}},
            "criticality": {"probabilities": {"material": 0.9, "limited": 0.1}},
        }

    fake_jev.handler = reply
    res = model_route.route_task(
        "Update ansible-playbook for vault backup",
        files=["ansible/group_vars/all.yml"],
        current_host="laptop",
    )
    assert res["host"] == "main-host"
    assert res["sensitivity"] == "restricted"
    assert res["target"]["provider"] in ("codex", "claude")  # never opencode/pi
    assert res["herdr_command"].startswith("hc run --bg --on main-host ")


def test_select_context_batched_noul(fake_jev):
    fake_jev.handler = lambda _s, _q: {"helm": {"noul": 0.91}, "vault": {"noul": 0.12}}
    res = context_select.select_context(
        "Update ArgoCD Helm chart values",
        [
            {"id": "helm", "when": "prompt mentions Helm or ArgoCD", "content": "Always lint charts."},
            {"id": "vault", "when": "prompt mentions Vault secrets", "content": "Never print tokens."},
        ],
    )
    assert [x["id"] for x in res["selected"]] == ["helm"]
    assert res["scores"]["helm"] == 0.91


def test_mcp_server_exposes_all_expected_tools():
    tools = asyncio.run(server.mcp.list_tools())
    names = {t.name for t in tools}
    assert names == {
        "choose_model",
        "choose_host",
        "route_task",
        "classify_sensitivity",
        "select_context",
        "ask",
    }


def test_agent_argv_per_provider():
    argv = model_route.agent_argv
    assert argv({"provider": "claude", "template": "claude", "model": "claude-opus-5-5", "effort": "high"}) == [
        "claude", "--model", "claude-opus-5-5", "--effort", "high"]
    assert argv({"provider": "codex", "template": "codex", "model": "gpt-5.5", "effort": "minimal"}) == [
        "codex", "-m", "gpt-5.5", "-c", 'model_reasoning_effort="minimal"']
    assert argv({"provider": "opencode", "template": "opencode", "model": "go/kimi", "variant": "high"}) == [
        "opencode", "-m", "go/kimi"]
    assert argv({"provider": "pi", "template": "pi", "model": "jev/free"}) == ["pi", "--model", "jev/free"]
    assert argv({"provider": "claude", "template": "claude", "effort": "xhigh"}) == ["claude", "--effort", "xhigh"]
    assert argv({"provider": "claude", "template": "claude", "effort": "minimal"}) == ["claude", "--effort", "low"]
    assert argv({"provider": "unknown", "template": "x", "model": "m"}) is None
    assert argv({"provider": "claude", "template": "claude"}) is None
    assert argv(None) is None


def test_route_task_returns_routed_argv_command(fake_jev, main_host):
    def reply(_state, questions):
        if "tier" in questions:
            return {"tier": {"choice": "standard", "confidence": 0.92, "probabilities": {"standard": 0.99}}}
        return {
            "role": {"probabilities": {"implement": 0.9, "design": 0.1}},
            "criticality": {"probabilities": {"material": 0.8, "limited": 0.2}},
            "host": {"probabilities": {"either": 0.85, "laptop": 0.1, "main-host": 0.05}},
        }

    fake_jev.handler = reply
    res = model_route.route_task(
        "Implement CSV export helper in src/report.py",
        current_host="laptop",
        budget_pressure={"opencode": 3, "claude": 0, "codex": 0},
    )
    assert res["herdr_command"] == "hc run --bg claude"
    assert res["agent_argv"][0] == "claude"
    assert res["target"]["model"] in res["agent_argv"]
    assert res["herdr_command_routed"] == "hc run --bg -- " + " ".join(res["agent_argv"])


def test_cli_choose_host_without_config_exits_2_with_clear_message(capsys):
    from use_jev import cli

    assert cli.main(["choose-host", "Run ansible-playbook site.yml"]) == 2
    err = capsys.readouterr().err
    assert "KSTACK_MAIN_HOST" in err
