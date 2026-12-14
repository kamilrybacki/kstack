"""The authoritative hooks block must not shrink what main-host registers today.

LIVE_HOOKS is a fixture copy of the hook commands registered on main-host (paths normalized to
/home/example). With the subscription flag on, the hub replaces the whole hooks key, so anything the
bundle does not render is wiped on the host.
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kstack_hub.bundle import build_bundle

ROOT = Path(__file__).resolve().parents[2]
HOME = '/home/example'
PROFILE = {'host': 'main-host', 'home': HOME, 'kstack_root': HOME + '/Code/kstack', 'harnesses': ['claude']}
JEV = HOME + '/.local/bin/jev-bridge --harness claude'
HANDOFF = 'node ' + HOME + '/Code/kstack/packages/herdr-handoff/dist/src/cli.js hook --provider claude --event {} --splicedock'
# (event, matcher, command, timeout)
LIVE_HOOKS = {
    ('PreToolUse', 'Bash', HOME + '/.claude/hooks/rtk-rewrite.sh', None),
    ('PreToolUse', 'mcp__t3-code__delegate_task|Agent', JEV + ' autoroute delegate', 5),
    ('UserPromptSubmit', None, JEV + ' context', 5),
    ('UserPromptSubmit', None, JEV + ' --timeout 8 autoroute prompt', 15),
    ('UserPromptSubmit', None, HANDOFF.format('prompt'), 10),
    ('PostToolUse', 'Edit|Write', HOME + '/.claude/hooks/ov-mirror-reminder.sh', 5),
    ('PostToolUse', 'Edit|Write|MultiEdit|NotebookEdit', JEV + ' autoroute edit', 5),
    ('Stop', None, JEV + ' autoroute stop', 5),
    ('Stop', None, HANDOFF.format('stop'), 10),
}
KNOWN_GAP = set()
EVENTS = {'prompt_submit': 'UserPromptSubmit', 'stop': 'Stop'}


def rendered_hooks():
    managed = json.loads(build_bundle(ROOT, PROFILE, 1, '2026-01-01T00:00:00Z', plugins=True).raw)['managed']
    out = set()
    for event, groups in managed['settings']['claude']['keys']['hooks'].items():
        for group in groups:
            for hook in group['hooks']:
                out.add((event, group.get('matcher'), hook['command'].replace('$HOME', HOME), hook.get('timeout')))
    for entry in managed['entries']['claude']:  # merged after the keys replacement
        out.add((EVENTS[entry['event']], None, ' '.join([entry['program'], *entry['args']]), entry['timeout_sec']))
    return out


def test_authoritative_hooks_are_a_superset_of_the_live_hooks_except_the_known_gap():
    missing = LIVE_HOOKS - rendered_hooks()
    assert missing == KNOWN_GAP


def test_paperclip_is_retired():
    assert not (ROOT / 'claude-home/hooks/paperclip-inbox.sh').exists()
    assert 'paperclip' not in (ROOT / 'claude-home/settings.json').read_text(encoding='utf-8')
    assert 'paperclip' not in rendered_hooks().__repr__()


def test_serena_and_jcodemunch_are_retired():
    assert 'jcodemunch' not in (ROOT / 'claude-home/settings.json').read_text(encoding='utf-8')
    assert 'serena' not in (ROOT / 'claude-home/settings.json').read_text(encoding='utf-8')
    assert 'serena' not in (ROOT / 'plugins/manifest.json').read_text(encoding='utf-8')
    assert 'jcodemunch' not in (ROOT / '.rulesync/mcp.jsonc').read_text(encoding='utf-8')
    assert 'jcodemunch' not in rendered_hooks().__repr__()
