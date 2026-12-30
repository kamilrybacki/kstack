#!/usr/bin/env python3
"""Get PaperDraw at the commit in UPSTREAM.json. Every file has to match MANIFEST.sha256.

    upstream.py FOLDER           download, check, and only then write into FOLDER
    upstream.py FOLDER --write   download and write MANIFEST.sha256 from it, for a new commit in UPSTREAM.json
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "MANIFEST.sha256"
SKIP = {"CLAUDE.md"}  # a link to AGENTS.md


def download() -> bytes:
    pin = json.loads((HERE / "UPSTREAM.json").read_text(encoding="utf-8"))
    with urllib.request.urlopen(f"{pin['repo']}/archive/{pin['commit']}.tar.gz", timeout=60) as answer:
        return answer.read()


def unpack(archive: bytes) -> dict[str, tuple[bytes, int]]:
    """Every file with its rights, without the folder that GitHub puts around them."""
    files = {}
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        for member in tar:
            name = member.name.partition("/")[2]
            if member.isdir() or name in SKIP:
                continue
            if not member.isfile() or not name or ".." in name.split("/"):
                raise ValueError(f"{member.name} is not a plain file")
            files[name] = (tar.extractfile(member).read(), 0o755 if member.mode & 0o100 else 0o644)
    return files


def checksums(files: dict[str, tuple[bytes, int]]) -> list[str]:
    return [f"{hashlib.sha256(data).hexdigest()}  {name}" for name, (data, _) in sorted(files.items())]


def main(args: list[str]) -> str | None:
    if not 1 <= len(args) <= 2 or args[0].startswith("-") or args[1:] not in ([], ["--write"]):
        return __doc__
    try:
        files = unpack(download())
    except (OSError, ValueError, tarfile.TarError) as error:
        return f"paperdraw: {error}"
    if args[1:]:
        MANIFEST.write_text("\n".join(checksums(files)) + "\n", encoding="utf-8")
    wrong = set(checksums(files)) ^ set(MANIFEST.read_text(encoding="utf-8").splitlines())
    if wrong:
        return "paperdraw: not as in MANIFEST.sha256: " + ", ".join(sorted({line.split("  ", 1)[1] for line in wrong}))
    for name, (data, rights) in files.items():
        path = Path(args[0], name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(rights)
    return None


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
