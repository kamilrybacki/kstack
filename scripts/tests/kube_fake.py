"""A fake Kubernetes API server for KstackSubscription objects, on 127.0.0.1 over plain HTTP.

It keeps the semantics KubeStore depends on:
- POST and PUT on the main resource write spec and metadata only; status is dropped.
- PUT on /status writes status only; spec is kept.
- POST of an existing name and a PUT with a stale metadata.resourceVersion return 409.
- A missing object returns 404. A request without the expected bearer token returns 401.
- resourceVersions are opaque and not sequential.
"""
import copy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import threading

PREFIX = '/apis/kstack.homelab/v1alpha1/namespaces/'
ROUTE = re.compile(r'/apis/kstack\.homelab/v1alpha1/namespaces/([a-z0-9-]+)/kstacksubscriptions'
                   r'(?:/([a-z0-9-]+)(/status)?)?')


class FakeKube:
    def __init__(self, token, validate=None):
        self.token = token
        self.validate = validate          # validate(obj) for every stored object
        self.objects = {}                 # (namespace, name) -> object
        self.requests = []                # (method, path, authorization header)
        self.before_write = None          # hook(fake, namespace, name), called before a write
        self.reply_headers = {}           # extra response headers, e.g. Retry-After
        self._counter = 0
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(('127.0.0.1', 0), _handler(self))
        self.url = f'http://127.0.0.1:{self._server.server_address[1]}'
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={'poll_interval': 0.02},
                                        daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()

    def next_version(self):
        self._counter += 1
        return str(7000 + self._counter * 37)

    def bump(self, namespace, name):
        """Simulate a concurrent writer: change the stored object's resourceVersion."""
        self.objects[(namespace, name)]['metadata']['resourceVersion'] = self.next_version()

    def handle(self, method, path, body):
        match = ROUTE.fullmatch(path)
        if not match:
            return 404, {'kind': 'Status', 'reason': 'NotFound'}
        namespace, name, status = match.groups()
        if method in ('POST', 'PUT') and self.before_write:   # outside the lock: it may call the API
            self.before_write(self, namespace, name or body['metadata']['name'])
        with self._lock:
            if method == 'GET' and name is None:
                items = [copy.deepcopy(o) for (ns, _), o in sorted(self.objects.items()) if ns == namespace]
                return 200, {'kind': 'KstackSubscriptionList', 'items': items}
            if method == 'GET' and not status:
                obj = self.objects.get((namespace, name))
                return (200, copy.deepcopy(obj)) if obj else (404, {'reason': 'NotFound'})
            if method == 'POST' and name is None:
                return self._create(namespace, body)
            if method == 'PUT' and name is not None:
                return self._replace(namespace, name, body, bool(status))
        return 405, {'reason': 'MethodNotAllowed'}

    def _create(self, namespace, body):
        name = body['metadata']['name']
        if (namespace, name) in self.objects:
            return 409, {'reason': 'AlreadyExists'}
        obj = {key: copy.deepcopy(body[key]) for key in ('apiVersion', 'kind', 'spec')}
        obj['metadata'] = {'name': name, 'namespace': namespace, 'resourceVersion': self.next_version()}
        return self._store(namespace, name, obj, 201)

    def _replace(self, namespace, name, body, status):
        current = self.objects.get((namespace, name))
        if current is None:
            return 404, {'reason': 'NotFound'}
        if body.get('metadata', {}).get('resourceVersion') != current['metadata']['resourceVersion']:
            return 409, {'reason': 'Conflict'}
        obj = copy.deepcopy(current)
        if status:
            obj['status'] = copy.deepcopy(body.get('status'))
        else:
            obj['spec'] = copy.deepcopy(body['spec'])
        obj['metadata']['resourceVersion'] = self.next_version()
        return self._store(namespace, name, obj, 200)

    def _store(self, namespace, name, obj, code):
        if self.validate:
            self.validate(obj)
        self.objects[(namespace, name)] = obj
        return code, copy.deepcopy(obj)


def _handler(fake):
    class Handler(BaseHTTPRequestHandler):
        def _serve(self):
            auth = self.headers.get('Authorization')
            fake.requests.append((self.command, self.path, auth))
            if auth != f'Bearer {fake.token}':
                return self._reply(401, {'reason': 'Unauthorized'})
            length = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            try:
                code, payload = fake.handle(self.command, self.path, body)
            except AssertionError as exc:   # a write that does not match the CRD
                code, payload = 422, {'reason': 'Invalid', 'message': str(exc)}
            self._reply(code, payload)

        def _reply(self, code, payload):
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            for key, value in fake.reply_headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = _serve

        def log_message(self, *args):
            pass
    return Handler
