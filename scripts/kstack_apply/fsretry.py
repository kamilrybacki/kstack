"""Bounded retry for Windows sharing violations (scanners, indexers and editors hold files briefly).

Only OSError with winerror 5 (access denied), 32 (sharing violation) or 33 (lock violation)
is retried. On POSIX those errors never carry a winerror, so every call is a plain pass-through.
Tests replace SLEEP to avoid real delays.
"""
from __future__ import annotations

import os
import time

RETRY_WINERRORS = frozenset({5, 32, 33})
DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8)
SLEEP = time.sleep


def call(operation, *args, **kwargs):
    attempt = 0
    while True:
        try:
            return operation(*args, **kwargs)
        except OSError as exc:
            if getattr(exc, 'winerror', None) not in RETRY_WINERRORS or attempt >= len(DELAYS):
                raise
            SLEEP(DELAYS[attempt])
            attempt += 1


def replace(source, target, **kwargs):
    return call(os.replace, source, target, **kwargs)


def unlink(path, *, missing_ok=False, **kwargs):
    try:
        return call(os.unlink, path, **kwargs)
    except FileNotFoundError:
        if not missing_ok:
            raise


def rmdir(path, **kwargs):
    return call(os.rmdir, path, **kwargs)


def rmtree(path):
    import shutil
    return call(shutil.rmtree, path)
