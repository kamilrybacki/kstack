"""Validate one kstack v1 contract instance against its JSON Schema.

Requires the ``jsonschema`` package (draft 2020-12).

Usage:
    python3 schemas/validate.py <contract-kind> <instance.json>

Exit codes:
    0  instance is valid
    2  instance is invalid, unreadable, or the schema is missing
"""
import json
import sys
from pathlib import Path

try:
    from jsonschema import Draft202012Validator, ValidationError
except ImportError as error:  # pragma: no cover - environment guard
    raise SystemExit("jsonschema is required: python3 -m pip install jsonschema") from error

ROOT = Path(__file__).resolve().parent


def load_schema(kind: str) -> dict:
    """Return the v1 schema for ``kind`` or raise ``FileNotFoundError``."""
    if kind not in {p.name.split(".")[0] for p in ROOT.glob("*.v1.schema.json")}:
        raise ValueError("unknown contract")
    path = ROOT / f"{kind}.v1.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


def validate(kind: str, instance: object) -> list:
    """Return a sorted list of validation errors for ``instance``."""
    schema = load_schema(kind)
    if not {"date-time", "uri"}.issubset(Draft202012Validator.FORMAT_CHECKER.checkers):
        return [ValidationError("missing format validators, run uv sync --frozen")]
    validator = Draft202012Validator(schema, format_checker=Draft202012Validator.FORMAT_CHECKER)
    errors = sorted(validator.iter_errors(instance), key=lambda e: list(e.absolute_path))
    if errors:
        return errors
    doc = instance
    for section in ("steps", "cases", "checks", "criteria", "evidence", "files"):
        rows = doc.get(section, [])
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            key = "path" if section == "files" else "id"
            ids = [row[key] for row in rows]
            if len(set(ids)) != len(ids):
                errors.append(ValidationError("duplicate " + section + " identifier"))
    if kind == "verification-report":
        run = doc["run"]
        pending = run["pending_response"]
        if pending and any(run[k] != pending[k] for k in ("step_id", "version")):
            errors.append(ValidationError("pending response mismatch"))
        if doc["verdict"] == "PASS":
            entries = doc["criteria"] + doc["reviews"] + list(doc["dimensions"].values())
            if (pending or any(e["revision"] != doc["revision"] or not e["evidence"].strip()
                               for e in entries + doc["checks"])
                    or any(e["exit"] != 0 for e in doc["checks"])
                    or any(e["status"] != "PASS" for e in doc["reviews"] + doc["criteria"])
                    or any(e["status"] not in ("PASS","WARN") for e in doc["dimensions"].values())):
                errors.append(ValidationError("PASS conflicts with evidence"))
            if "contract" in doc:
                for key in ("checks", "criteria"):
                    if set(doc["contract"][key]) - {i["id"] for i in doc[key]}:
                        errors.append(ValidationError("missing required " + key))
    return errors


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: validate.py <contract-kind> <instance.json>", file=sys.stderr)
        return 2
    kind, instance_path = argv[1], Path(argv[2])
    try:
        instance = json.loads(instance_path.read_text(encoding="utf-8"))
        errors = validate(kind, instance)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not errors:
        print(f"valid: {instance_path} ({kind} v1)")
        return 0
    for error in errors:
        location = "/".join(map(str, error.absolute_path)) or "<root>"
        print(f"{location}: {error.message}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
