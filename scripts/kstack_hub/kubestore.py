"""Hub generation store backed by KstackSubscription objects on a Kubernetes API server.

Same contract as FileStore. Spec (harnesses, enabled, plugins, override_digest) is written to the object
itself; status (target, applied, last_error) through the /status subresource. Every write carries
metadata.resourceVersion, so the API server does the compare-and-swap: HTTP 409 means someone else
wrote first. With `expected` the caller gets Conflict at once; without it the store re-reads and
retries a few times, then gives up with Conflict.

In-cluster config: the bearer token, CA and namespace come from the service-account directory;
the API host and port from KUBERNETES_SERVICE_HOST and KUBERNETES_SERVICE_PORT. The token is read
again for every request, so a rotated token is picked up. Plain http is only reachable by passing
`base_url` (tests). Error messages carry the HTTP status and reason, never the token or a body.
"""
import json
import os
from pathlib import Path
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from . import HubError
from .profile import HOST_ID
from .store import API_VERSION, KIND, Conflict, SubscriptionStore, new_object, utc_now

SA_DIR = Path('/var/run/secrets/kubernetes.io/serviceaccount')
PLURAL = 'kstacksubscriptions'
RETRIES = 5
TIMEOUT = 10
THROTTLE_STATUSES = (429, 503)   # the API server asking the client to come back shortly
THROTTLE_ATTEMPTS = 3            # requests made for one read, the first included
THROTTLE_BACKOFF = 0.5           # seconds before the second attempt; doubles each time
THROTTLE_CAP = 5                 # longest single pause, whatever Retry-After says
NAMESPACE = HOST_ID   # a namespace is a DNS-1123 label too


def in_cluster_url():
    host = os.environ.get('KUBERNETES_SERVICE_HOST')
    if not host:
        raise HubError('KUBERNETES_SERVICE_HOST is not set: not running in a cluster')
    port = os.environ.get('KUBERNETES_SERVICE_PORT') or '443'
    if ':' in host:
        host = f'[{host}]'
    return f'https://{host}:{port}'


class KubeStore(SubscriptionStore):
    def __init__(self, namespace=None, clock=utc_now, base_url=None, sa_dir=SA_DIR, timeout=TIMEOUT,
                 retries=RETRIES, sleep=time.sleep):
        super().__init__(clock)
        self.sa_dir = Path(sa_dir)
        self.base_url = (base_url or in_cluster_url()).rstrip('/')
        if urllib.parse.urlsplit(self.base_url).scheme not in ('http', 'https'):
            raise HubError('kubernetes API URL must be http(s)')
        self.namespace = namespace or self._read_namespace()
        if not NAMESPACE.fullmatch(self.namespace):
            raise HubError(f'namespace {self.namespace!r} is not a DNS-1123 label')
        self.timeout = timeout
        self.retries = retries
        self._sleep = sleep
        self._context = None

    def _read_namespace(self):
        try:
            return (self.sa_dir / 'namespace').read_text(encoding='utf-8').strip()
        except OSError as exc:
            raise HubError('no namespace given and none in the service-account directory') from exc

    # --- HTTP ----------------------------------------------------------------------------------

    def _collection(self):
        return f'/apis/{API_VERSION}/namespaces/{self.namespace}/{PLURAL}'

    def _ssl(self):
        if self._context is None:
            try:
                self._context = ssl.create_default_context(cafile=str(self.sa_dir / 'ca.crt'))
            except (OSError, ssl.SSLError) as exc:
                raise HubError('cannot load the service-account CA certificate') from exc
        return self._context

    def _token(self):
        try:
            return (self.sa_dir / 'token').read_text(encoding='utf-8').strip()
        except OSError as exc:
            raise HubError('cannot read the service-account token') from exc

    def _request(self, method, path, body=None):
        """(status code, decoded JSON). 404 and 409 are returned; other failures raise HubError.

        A read that meets 429 or 503 is tried again after a short, bounded pause (see `_pause`); it is
        idempotent, so repeating it is safe. Writes are never repeated here: their conflicts are
        handled by `_update`."""
        attempts = THROTTLE_ATTEMPTS if method == 'GET' else 1
        for attempt in range(1, attempts + 1):
            try:
                return self._send(method, path, body)
            except urllib.error.HTTPError as exc:
                if exc.code not in THROTTLE_STATUSES or attempt == attempts:
                    raise HubError(f'kubernetes API {method} {path}: HTTP {exc.code} {exc.reason}') from None
                self._sleep(self._pause(exc, attempt))

    def _pause(self, exc, attempt):
        """Seconds to wait before the next attempt: Retry-After when it is a non-negative number of
        seconds (an HTTP-date or junk is ignored), else exponential backoff; never over THROTTLE_CAP."""
        try:
            wanted = float(exc.headers.get('Retry-After'))
        except (AttributeError, TypeError, ValueError):
            wanted = -1
        if not 0 <= wanted < float('inf'):
            wanted = THROTTLE_BACKOFF * 2 ** (attempt - 1)
        return min(wanted, THROTTLE_CAP)

    def _send(self, method, path, body):
        """One HTTP exchange. An HTTPError other than 404 and 409 propagates to `_request`."""
        data = None if body is None else json.dumps(body).encode('utf-8')
        request = urllib.request.Request(self.base_url + path, data=data, method=method, headers={
            'Authorization': f'Bearer {self._token()}', 'Accept': 'application/json',
            'Content-Type': 'application/json'})
        context = self._ssl() if self.base_url.startswith('https:') else None
        where = f'kubernetes API {method} {path}'
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=context) as response:
                code, raw = response.status, response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 409):
                return exc.code, None
            raise
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, 'reason', exc)
            raise HubError(f'{where}: unreachable ({type(reason).__name__})') from None
        try:
            return code, json.loads(raw)
        except ValueError:
            raise HubError(f'{where}: response is not JSON') from None

    # --- reading -------------------------------------------------------------------------------

    def _read(self, host):
        code, obj = self._request('GET', f'{self._collection()}/{host}')
        if code == 404:
            return None
        return _checked(obj, host)

    def list(self):
        code, listing = self._request('GET', self._collection())
        if code == 404 or not isinstance(listing, dict) or not isinstance(listing.get('items'), list):
            raise HubError(f'kubernetes API: cannot list {PLURAL} (is the CRD installed?)')
        names = (item.get('metadata', {}).get('name') for item in listing['items'] if isinstance(item, dict))
        return sorted(name for name in names if isinstance(name, str) and HOST_ID.fullmatch(name))

    # --- writing -------------------------------------------------------------------------------

    def _update(self, host, change, part, expected=None, create=False):
        for _ in range(self.retries):
            done, result = self._attempt(host, change, part, expected, create)
            if done:
                return result
            if expected is not None:
                raise Conflict(f'store state for {host} changed (resource_version {expected} is stale)')
        raise Conflict(f'store state for {host} kept changing; gave up after {self.retries} attempts')

    def _attempt(self, host, change, part, expected, create):
        """One read-modify-write. (True, result), or (False, None) after a 409."""
        obj = self._read(host)
        if obj is None:
            if not create:
                raise HubError(f'no subscription for host {host}')
            if expected is not None:
                raise Conflict(f'store state for {host} does not exist')
            updated = new_object(host)
            result = change(updated)
            code, created = self._request('POST', self._collection(), _without_status(updated))
            if code == 409:
                return False, None
            if part == 'status':
                return self._put_status(host, updated, created['metadata']['resourceVersion']), result
            return True, result
        version = obj['metadata']['resourceVersion']
        if expected is not None and str(expected) != version:
            raise Conflict(f'store state for {host} changed (resource_version {version})')
        updated = json.loads(json.dumps(obj))  # never mutate what was read
        result = change(updated)
        if part == 'status':
            return self._put_status(host, updated, version), result
        code, _ = self._request('PUT', f'{self._collection()}/{host}', _without_status(updated))
        if code == 404:
            raise HubError(f'subscription for host {host} was deleted')
        return code != 409, result

    def _put_status(self, host, obj, version):
        body = dict(obj, metadata=dict(obj['metadata'], resourceVersion=version))
        code, _ = self._request('PUT', f'{self._collection()}/{host}/status', body)
        if code == 404:
            raise HubError(f'subscription for host {host} was deleted')
        return code != 409


def _without_status(obj):
    return {key: value for key, value in obj.items() if key != 'status'}


def _checked(obj, host):
    try:
        if obj['apiVersion'] != API_VERSION or obj['kind'] != KIND or obj['metadata']['name'] != host:
            raise ValueError('wrong object')
        if not isinstance(obj['metadata']['resourceVersion'], str) or not isinstance(obj['spec']['harnesses'], list):
            raise ValueError('wrong shape')
        if not isinstance(obj.get('status') or {}, dict):
            raise ValueError('wrong status')
    except (ValueError, KeyError, TypeError) as exc:
        raise HubError(f'KstackSubscription {host} from the API server is malformed') from exc
    return obj
