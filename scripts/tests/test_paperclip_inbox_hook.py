"""The shipped paperclip SessionStart hook reads its MCP URL from site config and stays silent without it."""
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / 'claude-home/hooks/paperclip-inbox.sh'
pytestmark = pytest.mark.skipif(os.name == 'nt', reason='posix hook')


def run(home: Path, env_extra: dict) -> subprocess.CompletedProcess:
    env = {'PATH': os.environ['PATH'], 'HOME': str(home), 'XDG_CONFIG_HOME': str(home / '.config'), **env_extra}
    return subprocess.run(['bash', str(HOOK)], env=env, capture_output=True, text=True, timeout=30)


def test_without_a_configured_url_the_hook_is_silent_and_succeeds(tmp_path):
    result = run(tmp_path, {'PAPERCLIP_HOOK_DEBUG': '1'})
    assert result.returncode == 0
    assert result.stdout == ''
    assert 'KSTACK_PAPERCLIP_MCP_URL' in result.stderr  # debug names the missing setting


def test_the_url_comes_from_the_kstack_env_file(tmp_path):
    cfg = tmp_path / '.config/kstack'
    cfg.mkdir(parents=True)
    (cfg / 'env').write_text('# c\nKSTACK_PAPERCLIP_MCP_URL="http://127.0.0.1:9/mcp"\n')
    (tmp_path / '.config/paperclip').mkdir()
    (tmp_path / '.config/paperclip/operator-token').write_text('x\n')
    result = run(tmp_path, {'PAPERCLIP_HOOK_DEBUG': '1'})
    assert result.returncode == 0 and result.stdout == ''
    assert '127.0.0.1:9' in result.stderr or 'refused' in result.stderr.lower()


def test_the_environment_overrides_the_env_file(tmp_path):
    result = run(tmp_path, {'PAPERCLIP_HOOK_DEBUG': '1', 'KSTACK_PAPERCLIP_MCP_URL': 'http://127.0.0.1:9/mcp'})
    assert result.returncode == 0 and result.stdout == ''
    assert 'KSTACK_PAPERCLIP_MCP_URL' not in result.stderr  # url found; fails later on the missing token
