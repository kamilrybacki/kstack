"""KSTACK_HUB_OWNS_MCP: the hub receiver becomes the only MCP config writer."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ('agents-sync.sh', 'agents-check.sh')


def _owns(tmp_path, *, env=None, env_file=None):
    """Exit status of hub_owns_mcp in a clean, temp-only environment."""
    xdg = tmp_path / 'xdg'
    (xdg / 'kstack').mkdir(parents=True, exist_ok=True)
    if env_file is not None:
        (xdg / 'kstack' / 'env').write_text(env_file)
    run_env = {'PATH': os.environ['PATH'], 'HOME': str(tmp_path), 'XDG_CONFIG_HOME': str(xdg)}
    run_env.update(env or {})
    proc = subprocess.run(
        ['bash', '-c', '. scripts/lib/host-tools.sh; hub_owns_mcp'],
        cwd=ROOT, env=run_env, capture_output=True, text=True,
    )
    return proc.returncode


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
def test_hub_does_not_own_mcp_by_default(tmp_path):
    assert _owns(tmp_path) != 0


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
def test_hub_owns_mcp_from_env_or_env_file(tmp_path):
    assert _owns(tmp_path, env={'KSTACK_HUB_OWNS_MCP': '1'}) == 0
    assert _owns(tmp_path, env_file='KSTACK_HUB_OWNS_MCP=1\n') == 0


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
@pytest.mark.parametrize('value', ['0', '', 'yes', 'true'])
def test_only_the_literal_1_turns_mcp_ownership_on(tmp_path, value):
    assert _owns(tmp_path, env={'KSTACK_HUB_OWNS_MCP': value}) != 0


@pytest.mark.skipif(os.name == 'nt', reason='bash scripts')
def test_mcp_and_instruction_flags_are_independent(tmp_path):
    assert _owns(tmp_path, env={'KSTACK_HUB_OWNS_INSTRUCTIONS': '1'}) != 0


def _code_lines(script):
    return [
        line.strip()
        for line in (ROOT / 'scripts' / script).read_text().splitlines()
        if not line.lstrip().startswith('#')
    ]


@pytest.mark.parametrize('script,expected', [('agents-sync.sh', 4), ('agents-check.sh', 4)])
def test_every_mcp_generate_is_guarded_by_the_flag(script, expected):
    lines = [line for line in _code_lines(script) if 'mcp_generate ' in line]
    assert len(lines) == expected
    for line in lines:
        assert line.startswith('hub_owns_mcp || '), line


def test_legacy_mcp_remove_loop_is_skipped_when_the_hub_owns_mcp():
    text = '\n'.join(_code_lines('agents-sync.sh'))
    assert 'claude mcp remove' in text and 'codex mcp remove' in text
    match = re.search(r'if ! hub_owns_mcp; then\n(.*?)\nfi\n(?=#|PI_DIR)', text, re.S)
    assert match, 'legacy removal must sit inside `if ! hub_owns_mcp`'
    assert 'claude mcp remove' in match.group(1)
    assert 'codex mcp remove' in match.group(1)


def test_env_example_documents_the_flag():
    example = (ROOT / 'config' / 'kstack.env.example').read_text()
    assert '#KSTACK_HUB_OWNS_MCP=1' in example
