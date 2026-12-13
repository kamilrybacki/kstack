"""Make a reviewable Splicedock skills root. Does not publish."""

import argparse
import json
from pathlib import Path

import yaml
from kstack_core.package import require

from kstack.dock import manifest
from kstack.flows import catalogue


def build(source, out):
    expected = set(catalogue()["skills"]) | {"kstack"}
    out.mkdir(parents=True, exist_ok=False)
    index = {}
    for name in sorted(expected):
        folder = source / name
        require(folder.resolve() == folder and folder.is_dir(), "unexpected skill path")
        files = {}
        for p in sorted(folder.rglob("*")):
            require(not p.is_symlink(), "symlink in skill")
            rel = p.relative_to(folder)
            if "__pycache__" in rel.parts or not p.is_file():
                continue
            require(
                p.suffix in (".md", ".json", ".py")
                and not any(x.startswith(".") for x in rel.parts),
                "unexpected resource " + str(rel),
            )
            files[rel.as_posix()] = p.read_bytes()
        meta = yaml.safe_load(files["SKILL.md"].decode().split("---", 2)[1])
        require(meta["name"] == name and meta["description"], "invalid metadata")
        if name == "kstack":
            require(json.loads(files["routes.json"]) == catalogue(), "routing drift")
        index[name] = manifest(files)
        for path, data in files.items():
            dest = out / "skills" / name / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    (out / "pins.json").write_text(json.dumps(index, indent=2))
    (out / "profile.fragment.yaml").write_text(
        yaml.safe_dump(
            {
                "skills": {"enabled": True, "dirs": ["/srv/kstack/skills"]},
                "profiles": {"kstack": {"skills": list(index), "tools": ["skills__*"]}},
            }
        )
    )
    (out / "AGENTS.fragment.md").write_bytes(
        (Path(__file__).resolve().parents[1] / "AGENTS.md").read_bytes()
    )
    (out / "mcp.fragment.json").write_text(
        json.dumps(
            {"mcpServers": {"kstack": {"command": "kstack", "args": ["serve"]}}},
            indent=2,
        )
    )
    return index


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    print(
        len(
            build(
                Path(__file__).resolve().parents[1] / "skills", parser.parse_args().out
            )
        ),
        "skills",
    )
