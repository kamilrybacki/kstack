"""hooks/registry.json -> kstack-apply managed entries for one host profile."""
import ntpath
import shlex

from . import HubError
from .profile import check_os
from kstack_apply.merge import EVENTS, HOOK_HARNESSES, SUPPORTED

REQUIRED = {'id', 'event', 'harnesses', 'command', 'timeout_sec', 'fail_open'}
OPTIONAL = {'description', 'matcher'}
FORBIDDEN = set('$`;|&<>\n\r')
# The registry names the kstack checkout as $HOME/Code/kstack. A host keeps it elsewhere, or has none.
CHECKOUT = '$HOME/Code/kstack'
# A receiver that advertises this feature takes entries for agy, pi and opencode as well.
HOOKS_FEATURE = 'hooks-v2'
UPGRADE_NOTE = 'receiver_upgrade_needed'


def _argv(command, harness, home, kstack_root=None, os_name='posix'):
    if not isinstance(command, str):
        raise HubError('hook command must be a string')
    text = command.replace('{harness}', harness)
    if (FORBIDDEN - {'$'}) & set(text):
        raise HubError('hook command uses shell syntax beyond $HOME and {harness}')
    try:
        tokens = shlex.split(text)
    except ValueError as exc:
        raise HubError('hook command does not parse') from exc
    if not tokens:
        raise HubError('hook command is empty')
    # Substitute after splitting, so a home with spaces or quotes stays one argument.
    return [_expand_token(token, home, kstack_root, os_name) for token in tokens]


def _in_checkout(token):
    return token == CHECKOUT or token.startswith(CHECKOUT + '/')


def needs_checkout(command):
    """True when a hook command points into the kstack checkout. Tokens are split with shlex, as
    rendering does, so a quoted path is seen; a command that does not parse is rejected there."""
    if not isinstance(command, str):
        return False
    try:
        tokens = shlex.split(command)
    except ValueError:
        return False
    return any(_in_checkout(t) for t in tokens)


def _expand_token(token, home, kstack_root, os_name):
    if kstack_root is not None and _in_checkout(token):
        return _join(kstack_root, token[len(CHECKOUT):], os_name)
    return _expand_home(token, home, os_name)


def _join(base, rest, os_name):
    # A Windows base takes backslash separators; the registry spells paths with "/".
    if os_name == 'windows' and rest:
        return base + ntpath.normpath(rest.replace('/', '\\'))
    return base + rest


def _expand_home(token, home, os_name='posix'):
    if token == '$HOME' or token.startswith('$HOME/'):
        token = _join(home, token[len('$HOME'):], os_name)
    elif '$' in token:
        raise HubError('hook command uses shell syntax beyond $HOME and {harness}')
    return token


def _check_hook(hook, seen):
    if not isinstance(hook, dict) or not REQUIRED <= set(hook) or set(hook) - REQUIRED - OPTIONAL:
        raise HubError('hook has missing or unknown keys')
    if not isinstance(hook['id'], str) or not hook['id'] or hook['id'] in seen:
        raise HubError('hook ids must be distinct non-empty strings')
    if hook['event'] not in EVENTS:
        raise HubError('unknown hook event')
    if not isinstance(hook['harnesses'], list) or not all(isinstance(h, str) for h in hook['harnesses']):
        raise HubError('hook harnesses must be a list of names')
    seen.add(hook['id'])


def render_entries(registry, harnesses, home, kstack_root=None, os_name='posix', features=None):
    """Return ({harness: [entry]}, notes) for the profile's harnesses.

    Hooks that run from the kstack checkout use `kstack_root`; without it they are left out.
    `features` is what the receiver advertised. agy, pi and opencode hooks are rendered only for a
    receiver with `hooks-v2`; an older one gets empty lists, which it accepts, and an upgrade note.
    """
    if not isinstance(registry, dict) or registry.get('version') != 1 or not isinstance(registry.get('hooks'), list):
        raise HubError('registry must be {"version": 1, "hooks": [...]}')
    check_os(os_name)
    seen = set()
    for hook in registry['hooks']:
        _check_hook(hook, seen)
    entries, notes = {}, []
    for harness in harnesses:
        entries[harness] = []
        wanted = [hook for hook in registry['hooks'] if harness in hook['harnesses']]
        if harness not in SUPPORTED and not (harness in HOOK_HARNESSES and HOOKS_FEATURE in (features or ())):
            if wanted:
                if harness in HOOK_HARNESSES:
                    notes.append(f'{UPGRADE_NOTE}: {len(wanted)} {harness} hook(s) not sent; the receiver lacks {HOOKS_FEATURE}')
                else:
                    notes.append(f'{harness}: {len(wanted)} hook(s) not rendered; kstack-apply has no {harness} adapter')
            else:
                notes.append(f'{harness}: no adapter; rendered as an empty list')
            continue
        for hook in wanted:
            if kstack_root is None and needs_checkout(hook['command']):
                notes.append(f"{harness}: hook {hook['id']} not rendered; host has no kstack_root")
                continue
            argv = _argv(hook['command'], harness, home, kstack_root, os_name)
            entry = {'id': hook['id'], 'event': hook['event'], 'program': argv[0], 'args': argv[1:],
                     'timeout_sec': hook['timeout_sec'], 'fail_open': hook['fail_open']}
            if 'matcher' in hook:
                entry['matcher'] = hook['matcher']
            entries[harness].append(entry)
    return entries, notes
