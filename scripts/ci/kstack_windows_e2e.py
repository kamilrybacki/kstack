"""Windows end-to-end check for the kstack receiver, driven by CI.

``keys DIR`` writes two throwaway ed25519 keys (hub signing, hub push).
``apply DIR LAUNCHER`` signs requests with the signing key and feeds them to the
installed ``kstack-apply.cmd`` over a real stdin pipe, then checks the result on disk.

Only disposable fixtures are used: example host id, fresh keys, temp directories.
Standard library only, so it runs before any pip install.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile

HOST = "main-host"
NAMESPACE = "kstack-bundle"
# CRLF, a lone CR, a DOS EOF byte and a UTF-8 BOM: text-mode I/O would mangle each of them.
PAYLOAD = b"\xef\xbb\xbfline one\r\nline two\rline three\n\x1a tail\x00end"


def keygen(path: Path) -> None:
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True)


def archive(name: str, content: bytes) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        info = tarfile.TarInfo(name)
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return out.getvalue()


def envelope(work: Path, key: Path, *, op: str, generation: int, bundle: bytes, managed: dict) -> bytes:
    header = {
        "v": 1, "op": op, "host": HOST, "generation": generation,
        "digest": "sha256:" + hashlib.sha256(bundle).hexdigest(),
        "issued_at": "2026-01-01T00:00:00Z", "managed": managed,
    }
    signed = work / "signed"
    signed.with_suffix(".sig").unlink(missing_ok=True)
    data = json.dumps(header, sort_keys=True, separators=(",", ":")).encode()
    signed.write_bytes(data)
    subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(key), "-n", NAMESPACE, str(signed)], check=True)
    signature = signed.with_suffix(".sig").read_bytes()
    return struct.pack(">I", len(data)) + data + struct.pack(">I", len(signature)) + signature + bundle


def receive(launcher: str, env: dict, request: bytes) -> tuple[int, dict]:
    # Bytes in, bytes out: nothing here goes through a shell pipeline or a text-mode stream.
    proc = subprocess.run([launcher], input=request, capture_output=True, env=env, timeout=120)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except ValueError:
        sys.exit(f"launcher produced no JSON (exit {proc.returncode}): {proc.stdout!r} {proc.stderr!r}")


def check(condition: bool, message: str) -> None:
    if not condition:
        sys.exit("FAIL: " + message)
    print("ok:", message)


def hook_commands(settings: Path) -> list[str]:
    """Commands of every hook in a harness settings file ([] when absent)."""
    if not settings.is_file():
        return []
    root = json.loads(settings.read_text(encoding="utf-8"))
    return [hook["command"] for groups in root.get("hooks", {}).values()
            for group in groups for hook in group.get("hooks", [])]


def runs_program(command: str, program: str) -> bool:
    """True when a rendered hook command invokes program.

    Windows renders an encoded PowerShell script, so the program name is only
    visible after decoding; POSIX renders the plain shell words.
    """
    marker = "-EncodedCommand "
    if os.name == "nt":
        if marker not in command:
            return False
        script = base64.b64decode(command.split(marker, 1)[1]).decode("utf-16le")
        return "& '" + program + "'" in script
    return command.split()[0] == program


def run_apply(work: Path, launcher: str) -> None:
    key = work / "hub-sign"
    home = work / "home"
    home.mkdir()
    state = work / "state"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KSTACK_", "SSH_", "XDG_"))}
    env.update(
        HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData" / "Roaming"),
        KSTACK_APPLY_STATE_DIR=str(state),
        XDG_CONFIG_HOME=str(work / "config"), XDG_STATE_HOME=str(work / "xdg-state"),
    )
    target = home / "payload.txt"
    managed = {
        "files": [{"source": "payload", "target": str(target)}],
        "entries": {"claude": [{"id": "hook-one", "event": "stop", "program": "tool", "args": [],
                                "timeout_sec": 3, "fail_open": True}]},
        "symlinks": [],
    }
    bundle = archive("payload", PAYLOAD)

    code, result = receive(launcher, env, envelope(work, key, op="status", generation=1, bundle=b"", managed={"files": [], "entries": {}, "symlinks": []}))
    check(code == 0 and result.get("ok") and result.get("host") == HOST, "signed status answers for this host")

    code, result = receive(launcher, env, envelope(work, key, op="apply", generation=1, bundle=bundle, managed=managed))
    check(code == 0 and result.get("ok"), "apply succeeds" if code == 0 else f"apply succeeds: {result}")
    check(target.read_bytes() == PAYLOAD, "payload landed byte for byte (CRLF, CR, 0x1A, BOM, NUL kept)")
    settings = home / ".claude" / "settings.json"
    commands = hook_commands(settings)
    check(len(commands) == 1, "one hook entry rendered into settings.json (found %d)" % len(commands))
    check(bool(commands) and runs_program(commands[0], "tool"), "hook command runs the declared program")

    code, result = receive(launcher, env, envelope(work, key, op="apply", generation=1, bundle=bundle, managed=managed))
    check(code != 0 and not result.get("ok"), "replayed generation is refused")

    code, result = receive(launcher, env, envelope(work, key, op="apply", generation=2, bundle=archive("x", b""), managed={"files": [], "entries": {}, "symlinks": []}))
    check(code == 0 and result.get("ok"), "second apply prunes the first")
    check(not target.exists(), "pruned payload is gone")
    check(not hook_commands(settings), "pruned hook entry is gone from settings.json")

    # Rollback restores the first generation from the retained release; this is the path that
    # compares stored journal paths with freshly planned ones through path_key on Windows.
    code, result = receive(launcher, env, envelope(work, key, op="rollback", generation=3, bundle=bundle, managed=managed))
    check(code == 0 and result.get("ok"), "rollback succeeds" if code == 0 else f"rollback succeeds: {result}")
    check(target.exists() and target.read_bytes() == PAYLOAD, "rollback restored the payload byte for byte")
    restored = hook_commands(settings)
    check(len(restored) == 1 and runs_program(restored[0], "tool"), "rollback restored the hook entry")

    other = work / "hub-other"
    keygen(other)
    code, result = receive(launcher, env, envelope(work, other, op="status", generation=4, bundle=b"", managed={"files": [], "entries": {}, "symlinks": []}))
    check(code != 0 and not result.get("ok"), "a request signed by another key is refused")


def main(argv: list[str]) -> None:
    if len(argv) == 2 and argv[0] == "keys":
        work = Path(argv[1])
        work.mkdir(parents=True, exist_ok=True)
        keygen(work / "hub-sign")
        keygen(work / "hub-push")
    elif len(argv) == 3 and argv[0] == "apply":
        run_apply(Path(argv[1]), argv[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
