"""SSH push and one-shot reconcile, end to end through a fake `ssh` that runs kstack-apply locally.

The shim is first on PATH. It records its argv, enforces the hub's exact option list, sets the SSH
environment a forced command would see, and runs scripts/kstack-apply against a tmp HOME. The real
ssh binary is never invoked and no host is contacted.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

import pytest

if sys.platform == 'win32':
    pytest.skip('hub server (store locking) uses fcntl and runs in a Linux container', allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kstack_apply import protocol  # noqa: E402
from kstack_hub import push as hubpush  # noqa: E402
from kstack_hub.store import FileStore  # noqa: E402
from hub_fixtures import PI_ONLY_MANIFEST  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SHA = 'b' * 40
ISSUED = '2026-01-01T00:00:00Z'

SHIM = r'''#!{python}
import json, os, subprocess, sys
CONFIG = {config!r}
argv = sys.argv[1:]
with open(CONFIG['log'], 'a') as log:
    log.write(json.dumps(argv) + '\n')
dest = argv[-1] if argv else ''
host = CONFIG['hosts'].get(dest)
def fail(message):
    sys.stderr.write('shim: ' + message + '\n')
    sys.exit(255)
if host is None:
    fail('unknown destination')
try:
    known = [a for a in argv if a.startswith('UserKnownHostsFile=')][0][len('UserKnownHostsFile='):]
    connect = [a for a in argv if a.startswith('ConnectTimeout=')][0][len('ConnectTimeout='):]   # follows --timeout
    expected = ['-F', 'none', '-T', '-a', '-x', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                '-o', 'UserKnownHostsFile=' + known, '-o', 'GlobalKnownHostsFile=/dev/null',
                '-o', 'IdentitiesOnly=yes', '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=' + connect,
                '-i', CONFIG['key'], '-p', str(host['port']), '--', dest]
except IndexError:
    fail('bad argv')
if argv != expected:
    fail('bad argv')
with open(known) as handle:
    if host['known_line'] not in handle.read().splitlines():
        fail('Host key verification failed.')
counter = host['counter']
calls = int(open(counter).read()) if os.path.exists(counter) else 0
open(counter, 'w').write(str(calls + 1))
modes = host['modes']
mode = modes[calls] if calls < len(modes) else 'normal'
if mode == 'unreachable':
    fail('connect to host port: Connection refused')
if mode.startswith('fail:'):
    fail(mode[5:])
if mode == 'sleep':
    os.execvp('sleep', ['sleep', '30'])
payload = sys.stdin.buffer.read()
if mode == 'oversize':
    sys.stdout.write('x' * (2 << 20))
    sys.exit(0)
if mode == 'garbage':
    sys.stdout.write('not json\n')
    sys.exit(0)
if mode == 'reject':
    sys.stdout.write(json.dumps({{'ok': False, 'host': host['id'], 'error': {{'code': 'invalid_request', 'message': 'nope'}}}}))
    sys.exit(1)
env = dict(host['env'], SSH_CONNECTION='10.0.0.1 50000 10.0.0.10 22', SSH_ORIGINAL_COMMAND='')
proc = subprocess.run([sys.executable, CONFIG['apply']], input=payload, capture_output=True, env=env)
if mode == 'lost_ack':
    sys.exit(255)
sys.stdout.buffer.write(proc.stdout)
sys.stderr.buffer.write(proc.stderr)
sys.exit(proc.returncode)
'''


def write(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    path.chmod(mode)


class Lab:
    """Hub-side files, receiver homes and the shim for a set of fixture hosts."""

    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.base_env = {k: v for k, v in os.environ.items() if not k.startswith(('KSTACK_', 'SSH_'))}
        self.base_env.update(HOME=str(tmp_path / 'hubhome'), XDG_CONFIG_HOME=str(tmp_path / 'hubconfig'),
                             XDG_STATE_HOME=str(tmp_path / 'hubstate'))
        self.signing_key = tmp_path / 'signing_key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.signing_key)],
                       check=True, env=self.base_env)
        self.ssh_key = tmp_path / 'ssh_key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(self.ssh_key)],
                       check=True, env=self.base_env)
        host_key = tmp_path / 'host_key'
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(host_key)],
                       check=True, env=self.base_env)
        self.host_key = ' '.join(host_key.with_suffix('.pub').read_text().split()[:2])
        self.allowed = tmp_path / 'allowed'
        self.allowed.write_text('kstack-hub ' + self.signing_key.with_suffix('.pub').read_text())
        self.bin = tmp_path / 'bin'
        self.bin.mkdir()
        self.log = tmp_path / 'ssh-argv.jsonl'
        self.hosts = {}
        self.inventory = tmp_path / 'inventory.json'
        self.store_dir = tmp_path / 'store'
        self.store = FileStore(self.store_dir)
        self.repo = tmp_path / 'repo'
        write(self.repo / 'pi/extensions/alpha.ts', b'alpha\n')
        write(self.repo / 'pi/extensions/beta.ts', b'beta\n')
        write(self.repo / 'pi/extensions/router.ts', b'export {}\n')
        write(self.repo / 'hub/bundle.json', PI_ONLY_MANIFEST)
        write(self.repo / 'hooks/registry.json', json.dumps({'version': 1, 'hooks': []}).encode())

    def add_host(self, host_id, address, modes=(), home=None, subscribe=True):
        root = self.tmp / host_id
        receiver_home = root / 'home'
        receiver_home.mkdir(parents=True)
        env = dict(self.base_env, HOME=str(receiver_home), XDG_CONFIG_HOME=str(root / 'config'),
                   XDG_STATE_HOME=str(root / 'state'), KSTACK_HOST_ID=host_id,
                   KSTACK_APPLY_ALLOWED_SIGNERS=str(self.allowed), KSTACK_APPLY_STATE_DIR=str(root / 'apply'))
        self.hosts[f'example@{address}'] = {
            'id': host_id, 'port': 22, 'env': env, 'modes': list(modes), 'counter': str(root / 'calls'),
            'known_line': f'{address} {self.host_key}'}
        entries = json.loads(self.inventory.read_text())['hosts'] if self.inventory.exists() else {}
        entries[host_id] = {'address': address, 'port': 22, 'user': 'example', 'host_key': self.host_key,
                            'home': home or str(receiver_home), 'harnesses': ['claude', 'codex', 'pi']}
        self.inventory.write_text(json.dumps({'version': 1, 'hosts': entries}))
        if subscribe:
            self.store.set_subscription(host_id, ['claude', 'pi'])
        self._write_shim()
        return receiver_home

    def set_modes(self, host_id, modes):
        for dest, host in self.hosts.items():
            if host['id'] == host_id:
                host['modes'] = list(modes)
                Path(host['counter']).unlink(missing_ok=True)
        self._write_shim()

    def _write_shim(self):
        config = {'log': str(self.log), 'key': str(self.ssh_key), 'hosts': self.hosts,
                  'apply': str(ROOT / 'scripts/kstack-apply')}
        write(self.bin / 'ssh', SHIM.format(python=sys.executable, config=config).encode(), 0o755)

    @property
    def env(self):
        return dict(self.base_env, PATH=f'{self.bin}{os.pathsep}{self.base_env.get("PATH", "")}')

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def reconcile(self, *extra, timeout='20'):
        proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-hub'), 'reconcile',
                               '--inventory', str(self.inventory), '--store', str(self.store_dir),
                               '--repo', str(self.repo), '--source-sha', SHA, '--issued-at', ISSUED,
                               '--signing-key', str(self.signing_key), '--ssh-key', str(self.ssh_key),
                               '--timeout', timeout, *extra],
                              capture_output=True, env=self.env, text=True)
        results = {r['host']: r for r in map(json.loads, proc.stdout.splitlines())}
        return proc, results


@pytest.fixture
def lab(tmp_path):
    if not shutil.which('ssh-keygen'):
        pytest.skip('ssh-keygen is required')
    return Lab(tmp_path)


def assert_shim_only(lab):
    """Every hub ssh invocation went through the shim (the log exists and is non-empty)."""
    assert lab.calls(), 'the ssh shim was not used'


# --- push ------------------------------------------------------------------------------------

def entry(lab, host_id='main-host'):
    from kstack_hub.inventory import load_inventory
    return load_inventory(lab.inventory)[host_id]


def test_ssh_argv_is_exact(lab):
    lab.add_host('main-host', '10.0.0.10')
    argv = hubpush.ssh_argv(entry(lab), lab.ssh_key, '/tmp/known')
    assert argv == ['ssh', '-F', 'none', '-T', '-a', '-x', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                    '-o', 'UserKnownHostsFile=/tmp/known', '-o', 'GlobalKnownHostsFile=/dev/null',
                    '-o', 'IdentitiesOnly=yes', '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=10',
                    '-i', str(lab.ssh_key), '-p', '22', '--', 'example@10.0.0.10']


@pytest.mark.parametrize('timeout, expected', [(120, 10), (20, 10), (21, 10), (10, 5), (5, 2), (2, 1), (1, 1)])
def test_connect_timeout_stays_inside_the_push_timeout(lab, timeout, expected):
    # ssh must give up on a dead host (-> offline) before the outer subprocess timeout fires (-> failing).
    lab.add_host('main-host', '10.0.0.10')
    argv = hubpush.ssh_argv(entry(lab), lab.ssh_key, '/tmp/known', timeout)
    assert f'ConnectTimeout={expected}' in argv


def status_envelope(lab, host_id='main-host'):
    from kstack_hub.bundle import build_bundle, envelope
    from kstack_hub.sign import sign
    profile = {'host': host_id, 'home': '/home/example', 'harnesses': ['claude']}
    bundle = build_bundle(lab.repo, profile, 0, ISSUED, 'status')
    return envelope(bundle, sign(bundle.raw, lab.signing_key))


def test_push_status_through_shim(lab):
    home = lab.add_host('main-host', '10.0.0.10')
    result = hubpush.push(entry(lab), status_envelope(lab), lab.ssh_key, env=lab.env)
    assert result.reply['ok'] is True and result.reply['preflight']['home'] == str(home)
    assert_shim_only(lab)
    assert lab.calls()[0][-1] == 'example@10.0.0.10'


@pytest.mark.parametrize('mode,transport', [
    ('sleep', 'timeout'), ('oversize', 'oversize'), ('garbage', 'no_json'), ('unreachable', 'no_json')])
def test_push_failures_are_unknown(lab, mode, transport):
    lab.add_host('main-host', '10.0.0.10', modes=[mode])
    result = hubpush.push(entry(lab), status_envelope(lab), lab.ssh_key, env=lab.env, timeout=2)
    assert result.reply is None and result.transport == transport
    assert hubpush.classify(result, 'main-host', 1, 'sha256:' + '0' * 64) == 'unknown'
    assert len(result.stderr) <= hubpush.MAX_STDERR + 32
    assert_shim_only(lab)


def test_push_nonzero_with_json_is_rejected(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['reject'])
    result = hubpush.push(entry(lab), status_envelope(lab), lab.ssh_key, env=lab.env)
    assert result.returncode == 1 and result.reply['ok'] is False
    assert hubpush.classify(result, 'main-host', 1, 'sha256:' + '0' * 64) == 'rejected'


def test_host_key_mismatch_is_unknown(lab):
    lab.add_host('main-host', '10.0.0.10')
    data = json.loads(lab.inventory.read_text())
    other = lab.tmp / 'other_host_key'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(other)], check=True, env=lab.base_env)
    data['hosts']['main-host']['host_key'] = ' '.join(other.with_suffix('.pub').read_text().split()[:2])
    lab.inventory.write_text(json.dumps(data))
    result = hubpush.push(entry(lab), status_envelope(lab), lab.ssh_key, env=lab.env)
    assert result.reply is None and 'Host key verification failed' in result.stderr


def test_recover_refused_over_ssh(lab):
    lab.add_host('main-host', '10.0.0.10')
    header = {'v': 1, 'op': 'recover', 'host': 'main-host', 'digest': 'sha256:' + hashlib.sha256(b'').hexdigest(),
              'generation': 0, 'issued_at': ISSUED, 'managed': {'entries': {}, 'files': [], 'symlinks': []}}
    raw = protocol.canonical(header)
    payload = struct.pack('>I', len(raw)) + raw + struct.pack('>I', 0)
    result = hubpush.push(entry(lab), payload, lab.ssh_key, env=lab.env)
    assert result.reply['ok'] is False and result.reply['error']['message'] == 'recover forbidden over SSH'
    assert_shim_only(lab)


# --- reconcile -------------------------------------------------------------------------------

def test_round_trip_in_sync_then_prune(lab):
    home = lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stderr
    first = results['main-host']
    assert first['status'] == 'applied' and first['generation'] == 1
    assert (home / '.pi/agent/extensions/alpha.ts').read_bytes() == b'alpha\n'
    assert (home / '.pi/agent/extensions/beta.ts').exists()
    assert (home / '.pi/agent/extensions/router.ts').exists()
    assert len(lab.calls()) == 2  # preflight status + apply
    state = lab.store.get('main-host')
    assert state['applied'] == {'generation': 1, 'digest': first['digest'], 'fingerprint': first['fingerprint'],
                                'at': state['applied']['at']}

    proc, results = lab.reconcile()
    assert proc.returncode == 0 and results['main-host']['status'] == 'in_sync'
    assert results['main-host']['generation'] == 1
    assert lab.store.get('main-host')['target']['generation'] == 1
    assert len(lab.calls()) == 3  # preflight only

    (lab.repo / 'pi/extensions/beta.ts').unlink()
    proc, results = lab.reconcile()
    assert proc.returncode == 0 and results['main-host']['status'] == 'applied'
    assert results['main-host']['generation'] == 2 and results['main-host']['digest'] != first['digest']
    assert not (home / '.pi/agent/extensions/beta.ts').exists()
    assert_shim_only(lab)


def test_header_only_change_is_pushed(lab):
    lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stderr
    first = results['main-host']
    hook = {'id': 'fixture-hook', 'event': 'stop', 'harnesses': ['claude'], 'command': 'true',
            'timeout_sec': 5, 'fail_open': True, 'description': 'fixture'}
    write(lab.repo / 'hooks/registry.json', json.dumps({'version': 1, 'hooks': [hook]}).encode())
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stderr
    second = results['main-host']
    assert second['digest'] == first['digest']  # the tar is unchanged; only the header differs
    assert second['status'] == 'applied' and second['generation'] == 2
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'in_sync' and results['main-host']['generation'] == 2


def test_key_content_never_in_argv_or_output(lab):
    lab.add_host('main-host', '10.0.0.10')
    proc, _ = lab.reconcile()
    secret_lines = [line for key in (lab.ssh_key, lab.signing_key) for line in key.read_text().splitlines()
                    if line and 'PRIVATE KEY' not in line]
    seen = lab.log.read_text() + proc.stdout + proc.stderr + ''.join(
        p.read_text() for p in lab.store_dir.glob('*.json'))
    assert all(line not in seen for line in secret_lines)
    assert 'PRIVATE KEY' not in seen
    assert all(call[call.index('-i') + 1] == str(lab.ssh_key) for call in lab.calls())


def test_lost_ack_is_resolved_by_status_probe(lab):
    home = lab.add_host('main-host', '10.0.0.10', modes=['normal', 'lost_ack', 'normal'])
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert results['main-host']['status'] == 'applied' and results['main-host']['generation'] == 1
    assert len(lab.calls()) == 3  # preflight, apply (ack lost), status probe
    assert (home / '.pi/agent/extensions/alpha.ts').exists()
    assert lab.store.get('main-host')['applied']['generation'] == 1
    (lab.repo / 'pi/extensions/beta.ts').unlink()
    _, results = lab.reconcile()
    assert results['main-host']['generation'] == 2  # never resends 1


def test_timeout_then_probe_records_failure_and_next_run_uses_new_generation(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['normal', 'sleep', 'normal'])
    proc, results = lab.reconcile(timeout='2')
    assert proc.returncode == 1
    assert results['main-host']['status'] == 'rejected'
    assert results['main-host']['error']['code'] == 'not_applied'
    state = lab.store.get('main-host')
    assert state['applied'] is None and state['target']['generation'] == 1 and state['last_error']
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'applied' and results['main-host']['generation'] == 2


def test_probe_failure_is_unknown(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['normal', 'garbage', 'unreachable'])
    proc, results = lab.reconcile()
    assert proc.returncode == 1 and results['main-host']['status'] == 'unknown'
    assert lab.store.get('main-host')['last_error']['code'] == 'unknown'


def test_rejected_apply(lab):
    lab.add_host('main-host', '10.0.0.10', modes=['normal', 'reject'])
    proc, results = lab.reconcile()
    assert proc.returncode == 1 and results['main-host']['status'] == 'rejected'
    assert results['main-host']['error']['code'] == 'invalid_request'
    assert len(lab.calls()) == 2  # a definite rejection is not probed


def test_home_mismatch_blocks_apply(lab):
    home = lab.add_host('main-host', '10.0.0.10', home='/home/example')
    proc, results = lab.reconcile()
    assert proc.returncode == 1
    assert results['main-host']['status'] == 'error' and results['main-host']['error']['code'] == 'home_mismatch'
    assert len(lab.calls()) == 1
    assert not (home / '.claude').exists()
    assert lab.store.get('main-host')['target'] is None


def test_one_offline_host_does_not_stop_another(lab):
    lab.add_host('broken-host', '10.0.0.11', modes=['unreachable'])
    home = lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    assert proc.returncode == 0
    assert results['broken-host']['status'] == 'offline'
    assert results['main-host']['status'] == 'applied'
    assert (home / '.pi/agent/extensions/alpha.ts').exists()


def test_one_failing_host_does_not_stop_another(lab):
    lab.add_host('broken-host', '10.0.0.11', modes=['fail:Permission denied (publickey).'])
    home = lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    assert proc.returncode == 1
    assert results['broken-host']['status'] == 'error'
    assert results['main-host']['status'] == 'applied'
    assert (home / '.pi/agent/extensions/alpha.ts').exists()


def test_subscription_outside_inventory_is_reported_and_skipped(lab):
    lab.add_host('main-host', '10.0.0.10')
    lab.store.set_subscription('ghost-host', ['claude'])
    lab.store.set_subscription('quiet-host', ['claude'], enabled=False)
    proc, results = lab.reconcile()
    assert proc.returncode == 1
    assert results['ghost-host']['status'] == 'error'
    assert results['ghost-host']['error']['code'] == 'not_in_inventory'
    assert 'quiet-host' not in results
    assert results['main-host']['status'] == 'applied'
    assert all(call[-1] == 'example@10.0.0.10' for call in lab.calls())


def test_host_filter(lab):
    lab.add_host('main-host', '10.0.0.10')
    lab.add_host('second-host', '10.0.0.11')
    proc, results = lab.reconcile('--host', 'second-host')
    assert proc.returncode == 0 and list(results) == ['second-host']


def test_pending_target_from_crash_is_not_reused(lab):
    """A target allocated before a crash (never pushed) is skipped: the next push uses a new generation."""
    lab.add_host('main-host', '10.0.0.10')
    lab.store.allocate('main-host', 'sha256:' + '9' * 64, SHA, 'apply', ISSUED)
    proc, results = lab.reconcile()
    assert proc.returncode == 0 and results['main-host']['generation'] == 2


def test_lost_store_floors_at_host_high_water(lab):
    lab.add_host('main-host', '10.0.0.10')
    lab.reconcile()
    for path in lab.store_dir.iterdir():
        path.unlink()
    lab.store.set_subscription('main-host', ['claude', 'pi'])
    (lab.repo / 'pi/extensions/beta.ts').unlink()
    proc, results = lab.reconcile()
    assert proc.returncode == 0 and results['main-host']['generation'] == 2


def test_state_command(lab):
    lab.add_host('main-host', '10.0.0.10')
    lab.reconcile()
    proc = subprocess.run([sys.executable, str(ROOT / 'scripts/kstack-hub'), 'state', '--store', str(lab.store_dir),
                           '--host', 'main-host'], capture_output=True, text=True, env=lab.env)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)['applied']['generation'] == 1


def test_drift_is_reapplied_with_a_new_generation_and_the_same_digest(lab):
    home = lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    first = results['main-host']
    assert first['status'] == 'applied' and first['generation'] == 1
    edited = home / '.pi/agent/extensions/alpha.ts'
    edited.write_bytes(b'local edit\n')
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stderr
    second = results['main-host']
    assert second['status'] == 'applied' and second['generation'] == 2
    assert second['digest'] == first['digest']
    assert second['drift'] == [str(edited)]
    assert edited.read_bytes() == b'alpha\n'
    backups = list((lab.tmp / 'main-host' / 'apply' / 'backups').rglob('*'))
    assert any(p.is_file() and p.read_bytes() == b'local edit\n' for p in backups)
    state = lab.store.get('main-host')
    assert state['drift'] is None and state['applied']['generation'] == 2
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'in_sync' and results['main-host']['generation'] == 2
    assert 'drift' not in results['main-host']


def test_failed_drift_repair_keeps_the_drift_paths_in_the_store(lab):
    home = lab.add_host('main-host', '10.0.0.10')
    lab.reconcile()
    edited = home / '.pi/agent/extensions/alpha.ts'
    edited.write_bytes(b'local edit\n')
    lab.set_modes('main-host', ['normal', 'reject'])
    proc, results = lab.reconcile()
    state = lab.store.get('main-host')
    assert state['drift']['paths'] == [str(edited)]
    assert 'local edit' not in json.dumps(state)
    # The cycle result carries the paths too, for a rejected repair.
    assert results['main-host']['status'] == 'rejected'
    assert results['main-host']['drift'] == [str(edited)]


def test_an_unknown_drift_repair_keeps_the_drift_paths(lab):
    home = lab.add_host('main-host', '10.0.0.10')
    lab.reconcile()
    edited = home / '.pi/agent/extensions/alpha.ts'
    edited.write_bytes(b'local edit\n')
    lab.set_modes('main-host', ['normal', 'garbage', 'garbage'])
    proc, results = lab.reconcile()
    state = lab.store.get('main-host')
    assert results['main-host']['status'] == 'unknown'
    assert state['drift']['paths'] == [str(edited)]
    assert results['main-host']['drift'] == [str(edited)]
    assert 'local edit' not in json.dumps(state)


def test_an_uncommitted_reserved_generation_is_not_recorded_as_applied(lab):
    lab.add_host('main-host', '10.0.0.10')
    _, results = lab.reconcile()
    digest = results['main-host']['digest']
    # An interrupted same-digest repair reserved generation 2 on the host without committing it.
    assert lab.store.allocate('main-host', digest, SHA, 'apply', ISSUED) == 2
    (lab.tmp / 'main-host' / 'apply' / 'generation').write_text('2')
    _, results = lab.reconcile()
    assert results['main-host']['status'] == 'in_sync' and results['main-host']['generation'] == 1
    assert lab.store.get('main-host')['applied']['generation'] == 1


# --- committed identity ----------------------------------------------------------------------

def _ctx(lab):
    return {'repo': lab.repo, 'issued_at': ISSUED, 'source_sha': SHA, 'signing_key': lab.signing_key,
            'ssh_key': lab.ssh_key, 'env': lab.env, 'timeout': 20}


def _run_host(lab, monkeypatch, identity=None, from_call=0):
    """reconcile_host in process, with replies rewritten to carry a different committed identity."""
    from kstack_hub import reconcile as hubreconcile
    from kstack_hub.inventory import load_inventory
    real, seen = hubreconcile.push, []

    def tampered(*args, **kwargs):
        result = real(*args, **kwargs)
        seen.append(result)
        if identity is not None and len(seen) > from_call and result.reply and 'committed_identity' in result.reply:
            result.reply['committed_identity'] = identity
        return result
    monkeypatch.setattr(hubreconcile, 'push', tampered)
    entry_ = load_inventory(lab.inventory)['main-host']
    return hubreconcile.reconcile_host(_ctx(lab), lab.store, 'main-host', entry_, ['claude', 'pi'])


def test_matching_identity_is_in_sync(lab, monkeypatch):
    lab.add_host('main-host', '10.0.0.10')
    assert lab.reconcile()[1]['main-host']['status'] == 'applied'
    assert _run_host(lab, monkeypatch)['status'] == 'in_sync'


def test_a_different_committed_identity_is_not_in_sync(lab, monkeypatch):
    lab.add_host('main-host', '10.0.0.10')
    assert lab.reconcile()[1]['main-host']['status'] == 'applied'
    outcome = _run_host(lab, monkeypatch, identity='f' * 64)
    assert outcome['status'] == 'applied' and outcome['generation'] == 2


def test_lost_ack_with_a_different_committed_identity_is_not_applied(lab, monkeypatch):
    lab.add_host('main-host', '10.0.0.10', modes=['normal', 'lost_ack', 'normal'])
    outcome = _run_host(lab, monkeypatch, identity='f' * 64, from_call=1)
    assert outcome['status'] == 'rejected' and outcome['error']['code'] == 'not_applied'
    assert lab.store.get('main-host')['applied'] is None


def test_lost_ack_with_the_matching_identity_is_applied(lab, monkeypatch):
    lab.add_host('main-host', '10.0.0.10', modes=['normal', 'lost_ack', 'normal'])
    outcome = _run_host(lab, monkeypatch)
    assert outcome['status'] == 'applied' and outcome['generation'] == 1


# --- reserved target identity ----------------------------------------------------------------

def _restart_with_target(lab, **allocate_kwargs):
    """Apply once, lose the store, then reserve a target for generation 1 as a restarted hub would."""
    lab.add_host('main-host', '10.0.0.10')
    assert lab.reconcile()[1]['main-host']['status'] == 'applied'
    persisted = lab.store.get('main-host')['target']
    for path in lab.store_dir.iterdir():
        path.unlink()
    lab.store.set_subscription('main-host', ['claude', 'pi'])
    assert lab.store.allocate('main-host', persisted['digest'], SHA, 'apply', ISSUED, **allocate_kwargs) == 1
    return persisted


def test_the_reserved_target_persists_its_identity(lab):
    lab.add_host('main-host', '10.0.0.10')
    lab.reconcile()
    assert len(lab.store.get('main-host')['target']['identity']) == 64


def test_a_restarted_hub_catches_up_only_with_a_matching_identity(lab):
    persisted = _restart_with_target(lab)
    first = lab.store.get('main-host')
    assert 'identity' not in first['target']
    outcome = lab.reconcile()[1]['main-host']
    # No identity reserved: never caught up, so a new generation is pushed.
    assert outcome['status'] == 'applied' and outcome['generation'] == 2
    assert persisted['digest'] == outcome['digest']


def test_a_restarted_hub_with_a_mismatched_identity_does_not_record_applied(lab):
    _restart_with_target(lab, identity='f' * 64)
    recorded = []
    real = lab.store.record_result
    lab.store.record_result = lambda host, generation, result, *a, **k: (recorded.append(generation), real(host, generation, result, *a, **k))[1]
    outcome = lab.reconcile()[1]['main-host']
    assert outcome['status'] == 'applied' and outcome['generation'] == 2
    assert 1 not in recorded, recorded


def test_a_restarted_hub_with_the_matching_identity_catches_up(lab):
    lab.add_host('main-host', '10.0.0.10')
    lab.reconcile()
    persisted = lab.store.get('main-host')['target']
    for path in lab.store_dir.iterdir():
        path.unlink()
    lab.store.set_subscription('main-host', ['claude', 'pi'])
    lab.store.allocate('main-host', persisted['digest'], SHA, 'apply', ISSUED, identity=persisted['identity'])
    recorded = []
    real = lab.store.record_result
    lab.store.record_result = lambda host, generation, result, *a, **k: (recorded.append(generation), real(host, generation, result, *a, **k))[1]
    in_process = _run_host_plain(lab)
    assert recorded and recorded[0] == 1, (recorded, in_process)


def _run_host_plain(lab, plugins=False):
    from kstack_hub import reconcile as hubreconcile
    from kstack_hub.inventory import load_inventory
    entry_ = load_inventory(lab.inventory)['main-host']
    return hubreconcile.reconcile_host(_ctx(lab), lab.store, 'main-host', entry_, ['claude', 'pi'], plugins=plugins)


# --- plugins flag ------------------------------------------------------------------------------

PLUGIN_MANIFEST = {
    'version': 1,
    'claude': {'marketplaces': {'example-market': {'repo': 'example/market'}},
               'plugins': {'alpha@example-market': {'enabled': True, 'version': '1.2.3', 'sha': ''}}},
}


def _plugin_lab(lab, plugins):
    """A host whose receiver has no claude CLI (PATH holds only ssh-keygen), so the manifest drifts."""
    write(lab.repo / 'plugins/manifest.json', json.dumps(PLUGIN_MANIFEST).encode())
    lab.add_host('main-host', '10.0.0.10')
    nopath = lab.tmp / 'receiver-path'
    nopath.mkdir()
    (nopath / 'ssh-keygen').symlink_to(shutil.which('ssh-keygen'))
    lab.hosts['example@10.0.0.10']['env']['PATH'] = str(nopath)
    lab._write_shim()
    lab.store.set_subscription('main-host', ['claude', 'pi'], plugins=plugins)


def test_plugins_flag_off_reports_drift_but_never_pushes_again(lab):
    _plugin_lab(lab, plugins=False)
    first = lab.reconcile()[1]['main-host']
    assert first['status'] == 'applied'
    allocated = lab.store.get('main-host')['target']['generation']
    pushes = len(lab.calls())
    second = lab.reconcile()[1]['main-host']
    assert second['status'] == 'in_sync' and second['generation'] == first['generation']
    assert second['plugins_drift'], second
    assert lab.store.get('main-host')['target']['generation'] == allocated
    assert len(lab.calls()) == pushes + 1  # the status preflight only


def test_plugins_failed_is_not_a_healthy_status():
    from kstack_hub import reconcile as hubreconcile
    assert 'plugins_failed' not in hubreconcile.HEALTHY_STATUSES
    assert 'plugins_failed' not in hubreconcile.OK_STATUSES


def test_applied_with_failed_plugin_steps_reports_plugins_failed_from_the_post_apply_drift(lab):
    _plugin_lab(lab, plugins=True)
    first = lab.reconcile()[1]['main-host']
    assert first['status'] == 'plugins_failed', first
    assert any(item['kind'] == 'cli_missing' for item in first['plugins_drift']), first
    # the files did land: the file-level result is recorded as applied
    assert lab.store.get('main-host')['applied']['generation'] == first['generation']


def test_plugins_flag_changes_the_pushed_identity(lab):
    _plugin_lab(lab, plugins=False)
    assert lab.reconcile()[1]['main-host']['status'] == 'applied'
    off = lab.store.get('main-host')['target']['identity']
    lab.store.set_subscription('main-host', ['claude', 'pi'], plugins=True)
    # the receiver has no claude CLI, so the file push lands and the plugin run fails
    assert lab.reconcile()[1]['main-host']['status'] == 'plugins_failed'
    assert lab.store.get('main-host')['target']['identity'] != off


def test_plugins_drift_keeps_the_action_field():
    from kstack_hub import reconcile as hubreconcile
    reply = {'plugins_drift': [{'harness': 'claude', 'kind': 'pending_step', 'target': 'alpha@example-market',
                                'action': 'install', 'detail': 'x', 'extra': 'dropped'}]}
    assert hubreconcile._plugins_drift(reply) == [
        {'harness': 'claude', 'kind': 'pending_step', 'target': 'alpha@example-market',
         'action': 'install', 'detail': 'x'}]


def test_info_only_version_differs_drift_does_not_block_in_sync(lab, monkeypatch):
    from kstack_hub import reconcile as hubreconcile
    _plugin_lab(lab, plugins=True)
    assert lab.reconcile()[1]['main-host']['status'] == 'plugins_failed'
    allocated = lab.store.get('main-host')['target']['generation']
    info = [{'harness': 'claude', 'kind': 'version_differs', 'target': 'alpha@example-market'}]
    monkeypatch.setattr(hubreconcile, '_plugins_drift', lambda reply: info)
    second = _run_host_plain(lab, plugins=True)
    assert second['status'] == 'in_sync', second
    assert second['plugins_drift'] == info
    assert lab.store.get('main-host')['target']['generation'] == allocated


# --- a timeout is never "applied" while plugin steps are incomplete -----------------------

def _timeout_after_real_push(monkeypatch, seen):
    """Run each push for real, but make the second one (the full apply) look like an SSH timeout."""
    from kstack_hub import reconcile as hubreconcile
    from kstack_hub.push import PushResult
    real, calls = hubreconcile.push, []

    def wrapped(entry, payload, key, env=None, timeout=None):
        calls.append(timeout)
        seen.append(timeout)
        result = real(entry, payload, key, env=env, timeout=timeout)
        if len(calls) == 2:
            return PushResult(reply=None, transport='timeout', stderr='', returncode=None)
        return result

    monkeypatch.setattr(hubreconcile, 'push', wrapped)


def test_timed_out_plugin_push_with_incomplete_steps_is_plugins_failed_not_applied(lab, monkeypatch):
    _plugin_lab(lab, plugins=True)
    seen = []
    _timeout_after_real_push(monkeypatch, seen)
    outcome = _run_host_plain(lab, plugins=True)
    assert outcome['status'] == 'plugins_failed', outcome
    assert any(item['kind'] == 'cli_missing' for item in outcome['plugins_drift']), outcome
    assert lab.store.get('main-host')['applied']['generation'] == outcome['generation']


def test_timed_out_push_without_plugin_drift_is_still_applied(lab, monkeypatch):
    _plugin_lab(lab, plugins=False)
    _timeout_after_real_push(monkeypatch, [])
    outcome = _run_host_plain(lab, plugins=False)
    assert outcome['status'] == 'applied', outcome


def test_plugin_carrying_push_uses_the_larger_plugins_timeout(lab, monkeypatch):
    _plugin_lab(lab, plugins=True)
    seen = []
    _timeout_after_real_push(monkeypatch, seen)
    ctx_timeouts = {'timeout': 20, 'plugins_timeout': 777}
    from kstack_hub import reconcile as hubreconcile
    original = _ctx
    monkeypatch.setitem(globals(), '_ctx', lambda lab_: {**original(lab_), **ctx_timeouts})
    _run_host_plain(lab, plugins=True)
    # preflight status, apply push, status probe
    assert seen == [20, 777, 20], seen
    assert hubreconcile.plugin_timeout({'timeout': 20}) == 20


def test_plain_push_keeps_the_default_timeout_even_when_plugins_timeout_is_set(lab, monkeypatch):
    _plugin_lab(lab, plugins=False)
    seen = []
    _timeout_after_real_push(monkeypatch, seen)
    original = _ctx
    monkeypatch.setitem(globals(), '_ctx', lambda lab_: {**original(lab_), 'plugins_timeout': 777})
    _run_host_plain(lab, plugins=False)
    assert seen == [20, 20, 20], seen


# --- plugin-only failures are not re-pushed every cycle --------------------------------------

def _apply_state(lab):
    state = lab.tmp / 'main-host' / 'apply'
    journal = state / 'journal.jsonl'
    backups = sorted(str(p) for p in (state / 'backups').rglob('*')) if (state / 'backups').exists() else []
    return (journal.read_bytes() if journal.exists() else b''), backups


def test_plugin_only_failure_is_not_repushed_within_the_backoff(lab):
    _plugin_lab(lab, plugins=True)
    first = lab.reconcile()[1]['main-host']
    assert first['status'] == 'plugins_failed', first
    generation = lab.store.get('main-host')['target']['generation']
    before, calls = _apply_state(lab), len(lab.calls())
    for _ in range(3):
        again = lab.reconcile()[1]['main-host']
        assert again['status'] == 'plugins_failed', again
        assert any(item['kind'] == 'cli_missing' for item in again['plugins_drift']), again
        assert again['generation'] == generation
    assert lab.store.get('main-host')['target']['generation'] == generation
    assert _apply_state(lab) == before
    assert len(lab.calls()) == calls + 3  # the status preflight only


def test_plugin_retry_after_the_backoff_is_a_converge_without_journal_or_backups(lab):
    _plugin_lab(lab, plugins=True)
    first = lab.reconcile()[1]['main-host']
    generation = lab.store.get('main-host')['target']['generation']
    before, calls = _apply_state(lab), len(lab.calls())
    again = lab.reconcile('--plugins-backoff', '0')[1]['main-host']
    assert again['status'] == 'plugins_failed' and again['generation'] == first['generation'], again
    assert lab.store.get('main-host')['target']['generation'] == generation
    assert _apply_state(lab) == before
    assert len(lab.calls()) == calls + 2  # the preflight and one converge push


def test_a_changed_bundle_is_pushed_again_with_a_new_generation(lab):
    _plugin_lab(lab, plugins=True)
    first = lab.reconcile()[1]['main-host']
    changed = json.loads(json.dumps(PLUGIN_MANIFEST))
    changed['claude']['plugins']['alpha@example-market']['version'] = '1.2.4'
    write(lab.repo / 'plugins/manifest.json', json.dumps(changed).encode())
    second = lab.reconcile()[1]['main-host']
    assert second['status'] == 'plugins_failed', second
    assert second['generation'] > first['generation']


def test_plugins_backoff_option_is_validated(lab):
    _plugin_lab(lab, plugins=True)
    proc, _ = lab.reconcile('--plugins-backoff', '-1')
    assert proc.returncode != 0


def test_plugins_failed_makes_the_cli_exit_non_zero(lab):
    _plugin_lab(lab, plugins=True)
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'plugins_failed'
    assert proc.returncode == 1


def test_receiver_rejects_converge_at_a_generation_it_has_not_committed(lab):
    from kstack_hub.bundle import build_bundle, envelope
    from kstack_hub.sign import sign
    _plugin_lab(lab, plugins=True)
    lab.reconcile()
    committed = lab.store.get('main-host')['target']['generation']
    profile = {'host': 'main-host', 'home': str(lab.tmp / 'main-host' / 'home'), 'harnesses': ['claude', 'pi']}
    replies = {}
    for generation in (committed + 1, committed - 1):
        bundle = build_bundle(lab.repo, profile, generation, ISSUED, 'converge', plugins=True)
        result = hubpush.push(entry(lab), envelope(bundle, sign(bundle.raw, lab.signing_key)), lab.ssh_key, env=lab.env)
        replies[generation] = result.reply
    assert all(reply and reply['ok'] is False for reply in replies.values()), replies
    assert lab.store.get('main-host')['target']['generation'] == committed


# --- hooks-v2 / opencode-agents-v1 end to end ---------------------------------------------------

def test_new_harness_hooks_and_agents_converge_to_in_sync(lab):
    home = lab.add_host('main-host', '10.0.0.10')
    inventory = json.loads(lab.inventory.read_text())
    inventory['hosts']['main-host']['harnesses'] = ['claude', 'codex', 'agy', 'pi', 'opencode']
    lab.inventory.write_text(json.dumps(inventory))
    lab.store.set_subscription('main-host', ['claude', 'agy', 'pi', 'opencode'])
    manifest = json.loads(PI_ONLY_MANIFEST)
    manifest['files'].append({'root': 'opencode/agent', 'pattern': '*.md', 'recursive': False,
                              'target': '.config/opencode/agent', 'harness': 'opencode'})
    write(lab.repo / 'hub/bundle.json', json.dumps(manifest).encode())
    write(lab.repo / 'opencode/agent/helper.md', b'# helper\n')
    hook = {'id': 'fixture-hook', 'event': 'stop', 'harnesses': ['claude', 'agy', 'pi', 'opencode'],
            'command': 'true', 'timeout_sec': 5, 'fail_open': True, 'description': 'fixture'}
    write(lab.repo / 'hooks/registry.json', json.dumps({'version': 1, 'hooks': [hook]}).encode())

    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stderr
    first = results['main-host']
    assert first['status'] == 'applied', first
    env = lab.hosts['example@10.0.0.10']['env']
    config = Path(env['XDG_CONFIG_HOME'])
    assert (config / 'opencode/agent/helper.md').read_bytes() == b'# helper\n'
    assert (config / 'opencode/plugin/hooks-registry.js').exists()
    assert (home / '.pi/agent/extensions/hooks-registry.ts').exists()
    assert 'fixture-hook' in (home / '.gemini/config/hooks.json').read_text()

    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stderr
    assert results['main-host']['status'] == 'in_sync'
    assert results['main-host']['generation'] == first['generation']

    # A local edit to a generated hook file is drift: status reports it and the hub re-pushes.
    pi_file = home / '.pi/agent/extensions/hooks-registry.ts'
    pi_file.write_bytes(pi_file.read_bytes() + b'// local edit\n')
    proc, results = lab.reconcile()
    assert proc.returncode == 0, proc.stderr
    assert results['main-host']['status'] == 'applied', results['main-host']
    assert results['main-host']['generation'] > first['generation']
    assert b'// local edit' not in pi_file.read_bytes()
    repaired = results['main-host']['generation']
    # The same for the opencode plugin.
    plugin = config / 'opencode/plugin/hooks-registry.js'
    plugin.write_bytes(plugin.read_bytes() + b'// local edit\n')
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'applied', results['main-host']
    assert b'// local edit' not in plugin.read_bytes()
    # A foreign key added to the shared agy file is not drift (no re-push loop) ...
    agy_file = home / '.gemini/config/hooks.json'
    agy = json.loads(agy_file.read_text(encoding='utf-8'))
    agy['user-hook'] = {'Stop': [{'type': 'command', 'command': 'echo hi', 'timeout': 1}]}
    agy_file.write_bytes(json.dumps(agy).encode('utf-8'))
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'in_sync', results['main-host']
    assert 'user-hook' in agy_file.read_text(encoding='utf-8')
    # ... but editing a kstack-owned agy entry is.
    agy = json.loads(agy_file.read_text(encoding='utf-8'))
    agy['fixture-hook']['Stop'][0]['command'] = 'tampered'
    agy_file.write_bytes(json.dumps(agy).encode('utf-8'))
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'applied', results['main-host']
    after = json.loads(agy_file.read_text(encoding='utf-8'))
    assert after['fixture-hook']['Stop'][0]['command'] != 'tampered' and 'user-hook' in after
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'in_sync', results['main-host']
    assert results['main-host']['generation'] >= repaired


def test_reconcile_applies_managed_mcp_through_the_real_receiver(lab):
    """The real preflight advertises mcp-v1, so the hub sends managed.mcp and the receiver writes it."""
    write(lab.repo / '.rulesync' / 'mcp.jsonc',
          json.dumps({'mcpServers': {'graft': {'command': 'graft', 'args': ['mcp']}}}).encode())
    home = lab.add_host('main-host', '10.0.0.10')
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'applied', (proc.stdout, proc.stderr)
    assert 'notes' not in results['main-host']
    config = json.loads((home / '.claude.json').read_text())
    assert config['mcpServers']['graft']['command'] == 'graft'
    # a second run finds the host in sync, with no drift on the MCP file
    proc, results = lab.reconcile()
    assert results['main-host']['status'] == 'in_sync', results
