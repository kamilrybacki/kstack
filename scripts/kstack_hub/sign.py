"""ssh-keygen -Y sign wrapper. The key is passed by path only; its content is never read."""
from pathlib import Path
import subprocess
import tempfile

from . import HubError

NAMESPACE = 'kstack-bundle'


def sign(raw, key):
    if not key:
        raise HubError('a signing key is required (--signing-key or KSTACK_HUB_SIGNING_KEY)')
    with tempfile.TemporaryDirectory(prefix='kstack-hub-') as tmp:
        header = Path(tmp) / 'header'
        header.write_bytes(raw)
        try:
            proc = subprocess.run(['ssh-keygen', '-Y', 'sign', '-q', '-f', str(key), '-n', NAMESPACE, str(header)],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, timeout=60)
            signature = header.with_name('header.sig').read_bytes() if proc.returncode == 0 else b''
        except (OSError, subprocess.TimeoutExpired):
            signature = b''
    if not signature:
        raise HubError('signing failed')
    return signature
