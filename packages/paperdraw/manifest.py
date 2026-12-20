#!/usr/bin/env python3
"""Pin of the vendored PaperDraw tree: sha256 of every file under upstream/.

    manifest.py --write   regenerate MANIFEST.sha256 after a deliberate upstream update
    manifest.py           verify the tree against MANIFEST.sha256 (exit 1 on drift)
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TREE = HERE / "upstream"
MANIFEST = HERE / "MANIFEST.sha256"


def compute() -> dict[str, str]:
    out: dict[str, str] = {}
    for path in sorted(p for p in TREE.rglob("*") if "__pycache__" not in p.parts and not p.is_dir()):
        rel = path.relative_to(TREE).as_posix()
        if path.is_symlink() or not path.is_file():
            out[rel] = "non-regular"  # symlinks and devices are never vendored: always drift
        else:
            out[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def render(hashes: dict[str, str]) -> str:
    return "".join(f"{digest}  {rel}\n" for rel, digest in hashes.items())


def load() -> dict[str, str]:
    result: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        digest, _, rel = line.partition("  ")
        if digest and rel:
            result[rel] = digest
    return result


def main(argv: list[str]) -> int:
    if argv[1:] not in ([], ["--write"]):
        print("usage: manifest.py [--write]", file=sys.stderr)
        return 2
    if argv[1:] == ["--write"]:
        bad = sorted(k for k, v in compute().items() if v == "non-regular")
        if bad:
            print("refusing to pin symlinks or special files: " + ", ".join(bad), file=sys.stderr)
            return 1
        MANIFEST.write_text(render(compute()), encoding="utf-8")
        print(f"wrote {MANIFEST.name}")
        return 0
    expected, actual = load(), compute()
    drift = sorted(k for k in expected.keys() | actual.keys() if expected.get(k) != actual.get(k))
    for rel in drift:
        print(f"drift: {rel}", file=sys.stderr)
    return 1 if drift else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
