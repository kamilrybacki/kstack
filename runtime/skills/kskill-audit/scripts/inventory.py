"""Read-only inventory of direct child skills and simple local Markdown links."""
import argparse
import json
import re
from pathlib import Path

import yaml


def inventory(root):
    issues, names, descriptions = [], {}, {}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        entry = folder / "SKILL.md"
        if folder.is_symlink() or entry.is_symlink():
            issues.append([folder.name, "skipped symlink"])
            continue
        try:
            head, metadata, body = entry.read_text(encoding="utf-8-sig").split("---", 2)
            doc = yaml.safe_load(metadata)
            name, desc = doc["name"], doc["description"]
            if head.strip() or not all(isinstance(s, str) and s.strip() for s in (name, desc, body)):
                raise ValueError()
        except (OSError, TypeError, KeyError, ValueError, yaml.YAMLError):
            issues.append([folder.name, "missing or invalid SKILL.md"])
            continue
        if name != folder.name:
            issues.append([folder.name, "name mismatch"])
        for table, key, label in ((names, name, "name"), (descriptions, " ".join(desc.lower().split()), "description")):
            if key in table:
                issues.append([folder.name, "same " + label + " as " + table[key]])
            else:
                table[key] = folder.name
        for link in re.findall(r"\]\(([^)\s]+)\)", body):
            path = link.split("#", 1)[0]
            if not path or re.match(r"^[a-zA-Z]+:", path):
                continue
            target = (folder / path).resolve()
            if not target.is_relative_to(folder.resolve()) or not target.exists():
                issues.append([folder.name, "missing or external link: " + path])
    if not names:
        issues.append(["catalog", "no valid skills"])
    return {"skills": len(names), "findings": issues}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        report = inventory(args.directory)
    except OSError as error:
        parser.error(str(error))
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(int(bool(report["findings"])))

