"""Header, archive and envelope assembly, checked with the receiver's own validators."""
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import struct

from . import HubError
from .hooks import render_entries
from .manifest import collect, exclusive_dirs, load_manifest
from .tarball import build_tar
from kstack_apply import protocol
from kstack_apply.merge import validate_entries

OPS = ('apply', 'status')


@dataclass(frozen=True)
class Bundle:
    raw: bytes
    tar: bytes
    summary: dict = field(default_factory=dict)


def _check(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except (protocol.ProtocolError, protocol.UnsafeTar, ValueError) as exc:
        raise HubError(f'rendered bundle rejected: {exc}') from exc


def build_bundle(repo, profile, generation, issued_at, op='apply'):
    if op not in OPS:
        raise HubError('op must be apply or status')
    if type(generation) is not int or generation < 0:
        raise HubError('generation must be a non-negative integer')
    repo = Path(repo)
    os_name = profile.get('os', 'posix')
    notes = []
    if op == 'status':
        tar, managed = b'', {'entries': {}, 'files': [], 'symlinks': []}
    else:
        try:
            registry = json.loads((repo / 'hooks/registry.json').read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise HubError('cannot read hooks/registry.json') from exc
        entries, notes = render_entries(registry, profile['harnesses'], profile['home'],
                                        profile.get('kstack_root'), os_name)
        _check(validate_entries, entries)
        manifest = load_manifest(repo / 'hub/bundle.json')
        files, symlinks = collect(repo, manifest, profile['harnesses'], os_name)
        tar = build_tar(repo, [m.source for m in files + symlinks])
        _check(protocol.validate_tar, tar, windows=os_name == 'windows')
        managed = {'entries': entries,
                   'files': [{'source': m.source, 'target': m.target} for m in files],
                   'symlinks': [{'source': m.source, 'target': m.target} for m in symlinks],
                   'harnesses': list(profile['harnesses'])}
        exclusive = exclusive_dirs(manifest, profile['harnesses'], os_name)
        if exclusive:
            managed['exclusive'] = exclusive
    digest = 'sha256:' + hashlib.sha256(tar).hexdigest()
    header = {'v': 1, 'op': op, 'host': profile['host'], 'digest': digest, 'generation': generation,
              'issued_at': issued_at, 'managed': managed}
    raw = _check(protocol.canonical, header)
    if len(raw) > protocol.MAX_HEADER:
        raise HubError('header exceeds the size limit')
    _check(protocol.check_header, json.loads(raw), tar, profile['host'])
    # Everything the host is told to install, minus generation and issued_at: a change here must be
    # pushed even when the tar digest is the same (hook entries, harnesses, home).
    fingerprint = 'sha256:' + hashlib.sha256(_check(protocol.canonical, {
        'host': profile['host'], 'op': op, 'digest': digest, 'managed': managed})).hexdigest()
    # Must match kstack_apply.core.managed_identity: the receiver reports it as committed_identity.
    identity = hashlib.sha256(json.dumps({'digest': digest, 'managed': managed}, sort_keys=True,
                                         separators=(',', ':')).encode()).hexdigest()
    summary = {'host': profile['host'], 'op': op, 'generation': generation, 'digest': digest,
               'fingerprint': fingerprint, 'identity': identity,
               'files': len(managed['files']), 'symlinks': len(managed['symlinks']),
               'entries': {h: len(e) for h, e in managed['entries'].items()}, 'notes': notes}
    return Bundle(raw, tar, summary)


def envelope(bundle, signature):
    if not signature or len(signature) > protocol.MAX_SIGNATURE:
        raise HubError('signature size out of bounds')
    return (struct.pack('>I', len(bundle.raw)) + bundle.raw
            + struct.pack('>I', len(signature)) + signature + bundle.tar)
