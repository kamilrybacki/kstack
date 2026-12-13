"""Static draft checks. No execution of scripts, conditions or tools."""
import argparse
import re
from pathlib import Path

import yaml


class Loader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        mapping = super().construct_mapping(node, deep)
        if len(node.value) != len(mapping):
            raise ValueError("duplicate YAML key")
        return mapping


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate(path, root):
    root = root.resolve(strict=True)
    doc = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=Loader)
    require(isinstance(doc, dict) and set(doc) == {"name", "version", "steps", "limits"},
            "expected name, version, steps and limits")
    require(doc["name"] == root.name and (root / "SKILL.md").is_file(), "wrong skill root")
    require(type(doc["version"]) is int and doc["version"] == 1, "expected version 1")
    limits = doc["limits"]
    require(isinstance(limits, dict) and set(limits) == {"max_repairs", "stop_on_no_progress"}
            and type(limits["max_repairs"]) is int and 0 <= limits["max_repairs"] <= 2
            and limits["stop_on_no_progress"] is True, "invalid repair limits")
    require(isinstance(doc["steps"], list) and doc["steps"], "missing steps")
    seen = set()
    for step in doc["steps"]:
        require(isinstance(step, dict), "expected mapping")
        key, kind = step["id"], step["type"]
        require(isinstance(key, str) and re.fullmatch(r"[a-z][a-z0-9_-]*", key)
                and key not in seen, "invalid or repeated step ID")
        seen.add(key)
        extra = {"script": {"run"}, "agent": {"capability"}, "tool": {"capability"}, "human": set()}[kind]
        require(set(step) <= {"id", "type", "inputs", "when"} | extra, f"{key}: unexpected fields")
        for field in extra | ({"when"} & set(step)):
            require(isinstance(step[field], str) and step[field].strip(), f"{key}: invalid {field}")
        values = step.get("inputs", [])
        require(isinstance(values, list) and all(isinstance(v, str) and v.strip() for v in values),
                f"{key}: expected symbolic inputs")
        if kind == "script":
            run = step["run"]
            require(re.fullmatch(r"[a-zA-Z0-9_./-]+", run) and not Path(run).is_absolute()
                    and ".." not in Path(run).parts, f"{key}: invalid path")
            target = (root / run).resolve(strict=True)
            require(target.is_relative_to(root) and target.is_file(), f"{key}: script outside skill")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("blueprint", type=Path)
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    try:
        validate(args.blueprint, args.root or args.blueprint.parent)
    except (ValueError, KeyError, OSError, TypeError, yaml.YAMLError) as error:
        parser.error(str(error))
    print("Draft structure and script paths OK. No execution performed.")

