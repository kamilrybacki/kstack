"""Migrate legacy, unversioned kverify files into the kstack v1 JSON contracts.

Usage:
    python3 schemas/migrate_legacy.py blueprint <legacy.yaml> [--out PATH]
    python3 schemas/migrate_legacy.py verification-report <contract.json> <report.json> [--out PATH]

Exit codes:
    0  migrated JSON is valid and was emitted
    2  refused input, unreadable/bad file, or the migrated instance is invalid

Only the two legacy kverify shapes below are migrated. Everything else (for
example ``kperf`` budget/measurements) is refused instead of guessed.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - environment guard
    yaml = None

USAGE = (
    "usage:\n"
    "  migrate_legacy.py blueprint <legacy.yaml> [--out PATH]\n"
    "  migrate_legacy.py verification-report <contract.json> <report.json> [--out PATH]"
)

SEMVER = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
DIMENSIONS = (
    "correctness",
    "completeness",
    "maintainability",
    "simplicity",
    "verification",
    "scope",
)


class MigrateError(Exception):
    """A refused or invalid migration; printed cleanly as exit code 2."""


def _load_json(path: str, label: str) -> dict:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise MigrateError(f"cannot read {label} {path}: {error}") from error
    try:
        data = json.loads(text)
    except ValueError as error:
        raise MigrateError(f"invalid JSON in {label} {path}: {error}") from error
    if not isinstance(data, dict):
        raise MigrateError(f"{label} {path} must contain a JSON object")
    return data


def _load_yaml(path: str) -> dict:
    if yaml is None:
        raise MigrateError("PyYAML is required to read YAML: python3 -m pip install pyyaml")
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as error:
        raise MigrateError(f"cannot read legacy YAML {path}: {error}") from error
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise MigrateError(f"invalid YAML in {path}: {error}") from error
    if not isinstance(data, dict):
        raise MigrateError(f"legacy YAML {path} must be a mapping")
    return data


def _check_existing_schema_version(document: dict, label: str) -> None:
    version = document.get("schema_version")
    if "schema_version" in document:
        raise MigrateError(
            f"{label} already declares schema_version {version!r}; "
            "only unversioned legacy input is migrated to v1"
        )


def _map_package_version(legacy_version: object) -> str:
    if isinstance(legacy_version, bool):
        raise MigrateError("legacy blueprint 'version' must be an integer or semver string")
    if isinstance(legacy_version, int):
        return f"{legacy_version}.0.0"
    if isinstance(legacy_version, str) and SEMVER.match(legacy_version):
        return legacy_version
    raise MigrateError(
        f"legacy blueprint 'version' must be an integer or semver string, got {legacy_version!r}"
    )


def migrate_blueprint(legacy: dict) -> dict:
    _check_existing_schema_version(legacy, "blueprint")
    if "version" not in legacy:
        raise MigrateError("legacy blueprint is missing its 'version'")
    instance: dict = {"kind": "blueprint", "schema_version": 1}
    if "name" in legacy:
        instance["name"] = legacy["name"]
    instance["package_version"] = _map_package_version(legacy["version"])
    for key in ("inputs", "conditions", "steps", "limits"):
        if key in legacy:
            instance[key] = legacy[key]
    return instance


def _evidence_or_default(entry: dict, fallback: str) -> str:
    evidence = entry.get("evidence")
    if isinstance(evidence, str) and evidence:
        return evidence
    return fallback


def _status_or_unknown(entry: dict) -> str:
    status = entry.get("status")
    if isinstance(status, str) and status:
        return status
    return "UNKNOWN"


def _map_checks(report: dict, revision: str) -> tuple[list, list, bool]:
    raw_checks = report.get("check") or {}
    if not isinstance(raw_checks, dict):
        raise MigrateError("legacy report 'check' must be an object keyed by check id")
    checks: list = []
    evidence: list = []
    for check_id, entry in raw_checks.items():
        if not isinstance(entry, dict):
            raise MigrateError(f"legacy check {check_id!r} must be an object")
        location = entry.get("evidence")
        if not isinstance(location, str) or not location:
            raise MigrateError(f"legacy check {check_id!r} is missing its evidence string")
        checks.append(
            {
                "id": check_id,
                "revision": entry.get("revision", revision),
                "exit": entry.get("exit"),
                "evidence": location,
            }
        )
        evidence.append({"id": f"check-{check_id}", "location": location})
    return checks, evidence, False


def _map_criteria(report: dict, revision: str) -> tuple[list, bool]:
    raw_criteria = report.get("criterion") or {}
    if not isinstance(raw_criteria, dict):
        raise MigrateError("legacy report 'criterion' must be an object keyed by criterion id")
    criteria: list = []
    missing = False
    for criterion_id, entry in raw_criteria.items():
        if not isinstance(entry, dict):
            raise MigrateError(f"legacy criterion {criterion_id!r} must be an object")
        status = _status_or_unknown(entry)
        if status == "UNKNOWN":
            missing = missing or "status" not in entry
        criteria.append(
            {
                "id": criterion_id,
                "revision": entry.get("revision", revision),
                "status": status,
                "evidence": _evidence_or_default(
                    entry, f"missing: no evidence for criterion {criterion_id}"
                ),
            }
        )
    return criteria, missing


def _map_dimensions(report: dict, revision: str) -> tuple[dict, bool]:
    raw_dimensions = report.get("dimension") or {}
    if not isinstance(raw_dimensions, dict):
        raise MigrateError("legacy report 'dimension' must be an object keyed by dimension name")
    dimensions: dict = {}
    missing = False
    for name in DIMENSIONS:
        entry = raw_dimensions.get(name)
        if not isinstance(entry, dict):
            missing = True
            dimensions[name] = {
                "revision": revision,
                "status": "UNKNOWN",
                "evidence": f"missing: no legacy dimension recorded for {name}",
            }
            continue
        status = _status_or_unknown(entry)
        if status == "UNKNOWN":
            missing = missing or "status" not in entry
        dimensions[name] = {
            "revision": entry.get("revision", revision),
            "status": status,
            "evidence": _evidence_or_default(
                entry, f"missing: no evidence for dimension {name}"
            ),
        }
    return dimensions, missing


def _map_reviews(report: dict, revision: str) -> list:
    raw_reviews = report.get("reviews") or []
    if not isinstance(raw_reviews, list):
        raise MigrateError("legacy report 'reviews' must be an array")
    reviews: list = []
    for entry in raw_reviews:
        if not isinstance(entry, dict):
            raise MigrateError("legacy report 'reviews' entries must be objects")
        reviews.append(
            {
                "provider": entry.get("provider"),
                "model": entry.get("model"),
                "independent": entry.get("independent", False),
                "revision": entry.get("revision", revision),
                "status": _status_or_unknown(entry),
                "evidence": _evidence_or_default(entry, "missing: no review evidence"),
            }
        )
    return reviews


def _derive_verdict(checks: list, criteria: list, dimensions: dict, reviews: list, missing: bool) -> str:
    statuses = [item["status"] for item in criteria]
    statuses += [entry["status"] for entry in dimensions.values()]
    statuses += [review["status"] for review in reviews]
    if "FAIL" in statuses or any(check.get("exit") not in (None, 0) for check in checks):
        return "FAIL"
    if missing or any(status != "PASS" for status in statuses):
        return "INCOMPLETE"
    return "PASS"


def migrate_report(contract: dict, report: dict) -> dict:
    _check_existing_schema_version(contract, "legacy contract")
    _check_existing_schema_version(report, "legacy report")
    revision = report.get("revision")
    if not isinstance(revision, str) or not revision:
        raise MigrateError("legacy report is missing a non-empty 'revision'")

    checks, evidence, checks_missing = _map_checks(report, revision)
    if not checks:
        raise MigrateError("legacy report has no checks to build evidence from")
    criteria, criteria_missing = _map_criteria(report, revision)
    dimensions, dimensions_missing = _map_dimensions(report, revision)
    reviews = _map_reviews(report, revision)
    missing = checks_missing or criteria_missing or dimensions_missing
    for field in ("checks", "criteria"):
        ids = contract.get(field)
        if not isinstance(ids, list) or not all(isinstance(k, str) and k.strip() for k in ids):
            raise MigrateError(f"invalid contract {field}")
        source = report.get({"criteria": "criterion", "checks": "check"}[field], {})
        missing |= not set(ids).issubset(source or {})
    entries = [item for section in ("criterion", "dimension", "check")
               for item in (report.get(section) or {}).values()]
    entries.extend(report.get("reviews") or [])
    for entry in entries:
        if not isinstance(entry, dict):
            raise MigrateError("invalid legacy entry")
        proof = entry.get("evidence")
        missing |= entry.get("revision") != revision or not isinstance(proof, str) or not proof.strip()
    missing |= any(check["exit"] is None for check in checks)
    levels = ("low", "standard", "high")
    try:
        risk = levels[max(levels.index(contract.get("risk")), levels.index(report.get("risk")))]
    except ValueError as exc:
        raise MigrateError("missing or invalid risk") from exc
    policy = "required" if risk == "high" else contract.get("policy", "preferred")
    if policy == "required":
        def actor(record):
            if not isinstance(record, dict):
                raise MigrateError("invalid actor")
            return [str(record.get(key) or "").strip().casefold() for key in ("provider", "model")]
        author = actor(contract.get("author"))
        missing |= not any(
            r["independent"] is True and r["status"] == "PASS"
            and all(a != b and a not in ("", "?", "unknown", "n/a")
                    and b not in ("", "?", "unknown", "n/a") for a, b in zip(author, actor(r)))
            for r in reviews
        )

    repairs = report.get("repairs", 0)
    if repairs is None:
        repairs = 0

    return {
        "kind": "verification-report",
        "schema_version": 1,
        "base": "legacy",
        "revision": revision,
        "evidence": evidence,
        "checks": checks,
        "criteria": criteria,
        "dimensions": dimensions,
        "reviews": reviews,
        "verdict": _derive_verdict(checks, criteria, dimensions, reviews, missing),
        "contract": {
            "criteria": contract.get("criteria"),
            "checks": contract.get("checks"),
            "risk": risk,
            "policy": policy,
            "author": contract.get("author"),
        },
        "run": {
            "run_id": f"legacy-{revision}",
            "step_id": "gate",
            "version": "1.0.0",
            "repairs": repairs,
            "pending_response": None,
        },
    }


def _format_errors(errors: list) -> str:
    lines = []
    for error in errors:
        location = "/".join(map(str, error.absolute_path)) or "<root>"
        lines.append(f"  {location}: {error.message}")
    return "\n".join(lines)


def _emit(kind: str, instance: dict, out_path: str | None) -> int:
    try:
        if __package__:
            from .validate import validate
        else:
            from validate import validate
    except SystemExit as error:  # jsonschema missing: validate.py exits with a message
        raise MigrateError(str(error)) from error
    errors = validate(kind, instance)
    if errors:
        raise MigrateError(
            f"migrated {kind} failed v1 validation:\n{_format_errors(errors)}"
        )
    text = json.dumps(instance, indent=2) + "\n"
    if out_path:
        try:
            Path(out_path).write_text(text, encoding="utf-8")
        except OSError as error:
            raise MigrateError(f"cannot write {out_path}: {error}") from error
        print(f"wrote {out_path} ({kind} v1)")
    else:
        sys.stdout.write(text)
    return 0


def _take_out(args: list) -> tuple[list, str | None]:
    rest: list = []
    out: str | None = None
    index = 0
    while index < len(args):
        arg = args[index]
        if arg == "--out":
            if index + 1 >= len(args):
                raise MigrateError("--out requires a path")
            out = args[index + 1]
            index += 2
        elif arg.startswith("--out="):
            out = arg.split("=", 1)[1]
            index += 1
        else:
            rest.append(arg)
            index += 1
    if out == "":
        raise MigrateError("empty output path")
    return rest, out


def main(argv: list) -> int:
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    kind = argv[0]
    try:
        if kind == "blueprint":
            rest, out = _take_out(argv[1:])
            if len(rest) != 1:
                raise MigrateError(
                    "usage: migrate_legacy.py blueprint <legacy.yaml> [--out PATH]"
                )
            instance = migrate_blueprint(_load_yaml(rest[0]))
            return _emit("blueprint", instance, out)
        if kind == "verification-report":
            rest, out = _take_out(argv[1:])
            if len(rest) != 2:
                raise MigrateError(
                    "usage: migrate_legacy.py verification-report "
                    "<contract.json> <report.json> [--out PATH]"
                )
            contract = _load_json(rest[0], "contract")
            report = _load_json(rest[1], "report")
            instance = migrate_report(contract, report)
            return _emit("verification-report", instance, out)
        if kind == "kperf":
            raise MigrateError(
                "refusing kperf: budget/measurements are runtime check inputs, "
                "not one of the six v1 contracts"
            )
        raise MigrateError(
            f"refusing unknown contract kind {kind!r}: expected 'blueprint' or "
            "'verification-report'"
        )
    except MigrateError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
