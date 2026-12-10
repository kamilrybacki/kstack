"""Hub generation store.

One KstackSubscription object per host, stored as `<store>/<host>.json` in the shape a Kubernetes
API server would hold it (see hub/crds/kstacksubscription.yaml). Generations strictly increase and
are never reused: allocate() persists the new target before anything is sent, so a crash or a lost
reply can only waste a generation, never resend one.

Every write takes an exclusive flock on `<host>.lock`, writes a private temp file, fsyncs it and
renames it over the old state. `expected` gives compare-and-swap on resource_version.
"""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

from . import HubError
from .profile import HARNESSES, HOST_ID, check_host_id

API_VERSION = 'kstack.homelab/v1alpha1'
KIND = 'KstackSubscription'
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
SOURCE_SHA = re.compile(r'[0-9a-f]{40}(?:[0-9a-f]{24})?')
OPS = ('apply', 'rollback')
STATUSES = ('applied', 'rejected', 'unknown', 'error')
ERROR_CODE = re.compile(r'[a-z][a-z0-9_]{0,63}')
MAX_MESSAGE = 500


class Conflict(HubError):
    """The stored resource_version no longer matches the caller's expected version."""


def utc_now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _host(host):
    return check_host_id(host, 'store host')


def _harnesses(harnesses):
    if (not isinstance(harnesses, list) or len(set(map(str, harnesses))) != len(harnesses)
            or any(h not in HARNESSES for h in harnesses)):
        raise HubError('subscription harnesses must be distinct names from ' + ', '.join(HARNESSES))
    return list(harnesses)


def _digest(digest, nullable=False):
    if digest is None and nullable:
        return None
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise HubError('digest must be sha256:<64 hex>')
    return digest


def _error(error, at):
    if not isinstance(error, dict) or not isinstance(error.get('code'), str) or not ERROR_CODE.fullmatch(error['code']):
        raise HubError('result error must carry a code')
    message = error.get('message')
    message = message[:MAX_MESSAGE] if isinstance(message, str) else ''
    return {'code': error['code'], 'message': message, 'at': at}


STATUS_KEYS = ('target', 'applied', 'last_error', 'drift', 'last_contact', 'first_seen')
MAX_DRIFT = 50
MAX_PATH = 1024


def view(obj):
    """The store-independent view of a KstackSubscription object. A missing status reads as empty."""
    status = obj.get('status') or {}
    return {'subscription': dict(obj['spec']), 'target': status.get('target'), 'applied': status.get('applied'),
            'last_error': status.get('last_error'), 'drift': status.get('drift'),
            'last_contact': status.get('last_contact'), 'first_seen': status.get('first_seen'),
            'resource_version': obj['metadata']['resourceVersion']}


def new_object(host):
    return {'apiVersion': API_VERSION, 'kind': KIND, 'metadata': {'name': host},
            'spec': {'harnesses': [], 'enabled': False, 'plugins': False, 'override_digest': None},
            'status': {key: None for key in STATUS_KEYS}}


class SubscriptionStore:
    """Validation and state changes shared by every backend.

    A backend implements `_read(host) -> obj | None`, `list()` and
    `_update(host, change, part, expected=None, create=False) -> result`, where `change(obj)` edits a
    copy of the object and `part` is 'spec' or 'status': the only part of the object the backend
    must persist (a Kubernetes API server writes the status subresource separately).
    """

    def __init__(self, clock=utc_now):
        self.clock = clock

    def get(self, host):
        obj = self._read(_host(host))
        return None if obj is None else view(obj)

    def set_subscription(self, host, harnesses, enabled=True, expected=None, plugins=False):
        harnesses = _harnesses(harnesses)
        if not isinstance(enabled, bool):
            raise HubError('subscription enabled must be a boolean')
        if not isinstance(plugins, bool):
            raise HubError('subscription plugins must be a boolean')

        def change(obj):
            obj['spec'].update(harnesses=harnesses, enabled=enabled, plugins=plugins)
        self._update(_host(host), change, 'spec', expected, create=True)

    def set_override(self, host, digest, expected=None):
        digest = _digest(digest, nullable=True)

        def change(obj):
            obj['spec']['override_digest'] = digest
        self._update(_host(host), change, 'spec', expected)

    def allocate(self, host, digest, source_sha, op, issued_at, minimum=0, expected=None, identity=None):
        """Persist a new target and return its generation: above every earlier one and `minimum`."""
        _digest(digest)
        if not isinstance(source_sha, str) or not SOURCE_SHA.fullmatch(source_sha):
            raise HubError('source sha must be a full lowercase git object id')
        if op not in OPS:
            raise HubError('target op must be apply or rollback')
        if not isinstance(issued_at, str) or not issued_at:
            raise HubError('issued_at must be a timestamp string')
        if type(minimum) is not int or minimum < 0:
            raise HubError('minimum generation must be a non-negative integer')

        def change(obj):
            status = _status(obj)
            seen = [minimum] + [status[k]['generation'] for k in ('target', 'applied') if status[k]]
            generation = max(seen) + 1
            status['target'] = {'generation': generation, 'digest': digest, 'source_sha': source_sha,
                                'op': op, 'issued_at': issued_at}
            if identity is not None:
                status['target']['identity'] = identity
            return generation
        return self._update(_host(host), change, 'status', expected)

    def record_result(self, host, generation, result, expected=None):
        """Record the outcome of pushing target `generation` (None: a failure before any target)."""
        if not isinstance(result, dict) or result.get('status') not in STATUSES:
            raise HubError('result status must be one of ' + ', '.join(STATUSES))
        at = self.clock()

        def change(obj):
            status = _status(obj)
            if generation is not None:
                if status['target'] is None or status['target']['generation'] != generation:
                    raise HubError(f'generation {generation} is not the current target for {host}')
            if result['status'] == 'applied':
                if generation is None:
                    raise HubError('an applied result needs a generation')
                status['applied'] = {'generation': generation, 'digest': _digest(result.get('digest')), 'at': at}
                if result.get('fingerprint') is not None:
                    status['applied']['fingerprint'] = _digest(result['fingerprint'])
                status['last_error'] = None
                status['drift'] = None
            else:
                status['last_error'] = _error(result.get('error'), at)
        self._update(_host(host), change, 'status', expected)

    def record_drift(self, host, paths, expected=None):
        """Record the paths (never contents) a host reported as drifted; capped at MAX_DRIFT."""
        if (not isinstance(paths, list) or not paths
                or not all(isinstance(path, str) and path for path in paths)):
            raise HubError('drift must be a non-empty list of paths')
        at = self.clock()

        def change(obj):
            _status(obj)['drift'] = {'paths': [path[:MAX_PATH] for path in paths[:MAX_DRIFT]], 'at': at}
        self._update(_host(host), change, 'status', expected)

    def record_contact(self, host, reached, expected=None):
        """Note one attempt to reach a host; returns the reference time for the offline threshold.

        `first_seen` is set once, at the first attempt. `last_contact` moves forward only when the
        host answered (`reached`). The reference is the last contact, else the first appearance."""
        if not isinstance(reached, bool):
            raise HubError('reached must be a boolean')
        now = self.clock()

        def change(obj):
            status = _status(obj)
            if status['first_seen'] is None:
                status['first_seen'] = now
            if reached:
                status['last_contact'] = now
            return status['last_contact'] or status['first_seen']
        return self._update(_host(host), change, 'status', expected)


def _status(obj):
    """obj's status with every field present (an API server omits status until the first write)."""
    status = obj.get('status') or {}
    obj['status'] = {key: status.get(key) for key in STATUS_KEYS}
    return obj['status']


class FileStore(SubscriptionStore):
    def __init__(self, directory, clock=utc_now):
        super().__init__(clock)
        self.directory = Path(directory)

    # --- reading -------------------------------------------------------------------------------

    def _path(self, host):
        return self.directory / f'{_host(host)}.json'

    def _read(self, host):
        try:
            text = self._path(host).read_text(encoding='utf-8')
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise HubError(f'cannot read store state for {host}') from exc
        try:
            obj = json.loads(text)
            if obj['apiVersion'] != API_VERSION or obj['kind'] != KIND or obj['metadata']['name'] != host:
                raise ValueError('wrong object')
            int(obj['metadata']['resourceVersion'])
            obj['spec']['harnesses'], obj['status']['target']  # noqa: B018 - shape check
        except (ValueError, KeyError, TypeError) as exc:
            raise HubError(f'store state for {host} is corrupt') from exc
        return obj

    def list(self):
        if not self.directory.is_dir():
            return []
        return sorted(p.stem for p in self.directory.glob('*.json')
                      if not p.name.startswith('.') and HOST_ID.fullmatch(p.stem))

    # --- writing -------------------------------------------------------------------------------

    def _update(self, host, change, part, expected=None, create=False):
        """Lock, read, CAS-check, apply `change(obj) -> result`, write atomically. Returns result.

        A file holds the whole object, so `part` does not matter here."""
        _host(host)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.directory, 0o700)
        lock_path = self.directory / f'{host}.lock'
        with open(os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600), 'r+b') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            obj = self._read(host)
            if obj is None:
                if not create:
                    raise HubError(f'no subscription for host {host}')
                obj = new_object(host)
                obj['metadata']['resourceVersion'] = '0'
            version = obj['metadata']['resourceVersion']
            if expected is not None and str(expected) != version:
                raise Conflict(f'store state for {host} changed (resource_version {version})')
            updated = json.loads(json.dumps(obj))  # never mutate what was read
            result = change(updated)
            updated['metadata']['resourceVersion'] = str(int(version) + 1)
            self._write(host, updated)
            return result

    def _write(self, host, obj):
        data = (json.dumps(obj, indent=2, sort_keys=True) + '\n').encode('utf-8')
        fd, tmp = tempfile.mkstemp(prefix=f'.{host}.json.', suffix='.tmp', dir=self.directory)
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._path(host))
        except BaseException:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
            raise
        directory = os.open(self.directory, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
