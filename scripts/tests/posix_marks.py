"""Shared pytest marks for tests that genuinely need POSIX behaviour.

Each mark carries a precise reason. Windows semantics for the same areas are covered by
test_kstack_apply_windows.py, test_kstack_apply_windows_core.py and test_kstack_apply_junctions.py,
which run on every OS.
"""
import os
import sys

import pytest

IS_WINDOWS = os.name == 'nt'

SYMLINKS = pytest.mark.skipif(
    IS_WINDOWS,
    reason='plants POSIX symlinks and asserts their no-follow handling; Windows symlink creation needs a privilege '
           'and junction/reparse handling is covered by test_kstack_apply_junctions.py')
MODES = pytest.mark.skipif(
    IS_WINDOWS,
    reason='asserts POSIX permission bits; on Windows chmod only toggles the read-only attribute')
FLOCK = pytest.mark.skipif(
    IS_WINDOWS,
    reason='holds the apply lock with fcntl.flock; the Windows lock is a different primitive covered by test_kstack_apply_storage.py')
FIFO = pytest.mark.skipif(
    IS_WINDOWS,
    reason='needs os.mkfifo, which Windows does not have')
DIR_FSYNC = pytest.mark.skipif(
    IS_WINDOWS,
    reason='directory fsync is a POSIX durability step; Windows cannot open a directory for sync')
RENAME_EXCHANGE = pytest.mark.skipif(
    sys.platform != 'linux',
    reason='release cache repair needs renameat2 RENAME_EXCHANGE (Linux only); other platforms refuse the repair')
TAR_LINKS = pytest.mark.skipif(
    IS_WINDOWS,
    reason='Windows receivers refuse tar links, so extracting them safely is POSIX-only')
LOCAL_SYNC = pytest.mark.skipif(
    IS_WINDOWS,
    reason='compares the receiver with scripts/hooks-sync.py, the POSIX local writer (POSIX command quoting, $HOME '
           'expansion); the Windows receiver encodes commands for PowerShell and is covered by test_kstack_apply_adapters.py')
