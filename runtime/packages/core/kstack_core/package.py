"""Verify the complete dependency graph before returning executable bytes."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from jsonschema import Draft202012Validator


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def encode(value):
    return json.dumps(
        value, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def decode(raw):
    def unique(pairs):
        data = dict(pairs)
        require(len(data) == len(pairs), "duplicate key")
        return data

    result = json.loads(raw, object_pairs_hook=unique)
    encode(result)
    return result


def read(path):
    return decode(Path(path).read_bytes())


def confined(root, name):
    parts = name.split("/")
    require(
        not PureWindowsPath(name).drive
        and "\\" not in name
        and all(
            re.fullmatch(r"[a-zA-Z0-9._-]+", p)
            and p not in (".", "..")
            and not p.endswith(".")
            for p in parts
        ),
        "invalid path",
    )
    path = root
    for part in parts:
        path = path / part
        require(
            not path.is_symlink() and path.resolve() == path,
            "link outside package or alias",
        )
    return path


@dataclass
class Package:
    plan: dict
    digest: str
    files: dict
    dependencies: dict


def load(root, schema_dir):
    root = Path(root).resolve()

    def validate(kind, obj):
        schema = read(Path(schema_dir) / (kind + ".v1.schema.json"))
        error = next(Draft202012Validator(schema).iter_errors(obj), None)
        require(error is None, f"invalid {kind}: {error.message if error else ''}")

    lock = read(confined(root, "kstack.lock"))
    validate("kstack-lock", lock)
    pin = lock["package"]
    require(
        lock["pinned"] and lock["provider"] == "local" and pin["name"] == "kverify",
        "expected local pin for kverify",
    )
    files, versions, manifests = {}, {}, {}

    def visit(name, version, ancestors):
        require(name not in ancestors, "dependency cycle")
        if name in versions:
            require(versions[name] == version, "version conflict")
            return
        base = confined(root, "skills/" + name)
        raw = confined(base, "skill-manifest.v1.json").read_bytes()
        doc = decode(raw)
        validate("skill-manifest", doc)
        require(
            (doc["name"], doc["package_version"]) == (name, version),
            "manifest mismatch",
        )
        versions[name] = version
        manifests[name] = sha(raw)
        names = set()
        for item in doc["files"]:
            rel = item["path"]
            require(rel.casefold() not in names, "duplicate package file")
            names.add(rel.casefold())
            data = confined(base, rel).read_bytes()
            require(
                len(data) == item["size"] and sha(data) == item["sha256"],
                "changed " + rel,
            )
            files[name + "/" + rel] = data
        require(name + "/SKILL.md" in files, "missing instructions")
        for dep in doc.get("dependencies", []):
            visit(dep["name"], dep["version"], ancestors | {name})

    visit("kverify", pin["version"], set())
    require(sha(encode(manifests)) == pin["digest"], "lock digest mismatch")
    plan = decode(files["kverify/blueprint.v1.json"])
    validate("blueprint", plan)
    require(
        (plan["name"], plan["package_version"]) == ("kverify", pin["version"]),
        "wrong plan",
    )
    ids = set()
    for step in plan["steps"]:
        require(step["id"] not in ids, "duplicate step")
        ids.add(step["id"])
        if step["type"] == "script":
            require(step["run"] in files, "undeclared script")
    return Package(plan, pin["digest"], files, versions)
