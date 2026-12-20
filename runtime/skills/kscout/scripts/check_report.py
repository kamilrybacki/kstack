"""Check a kscout report: verdicts, coverage and verbatim citations. Reads a file, runs nothing else."""

import json
import re
import sys
from pathlib import Path

VERDICTS = {"Matches", "Does not match", "Needs review"}
BASES = {"documented", "unknown"}
MAX_CITATIONS = 3


def squash(text):
    """Collapse whitespace only: line wrapping in a README must not break a quote, case must."""
    return re.sub(r"\s+", " ", text).strip()


def norm(value):
    """Identity of ids and repositories: case-insensitive, surrounding blanks ignored."""
    return value.strip().casefold() if isinstance(value, str) else value


def no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    need(len(keys) == len(set(keys)), "duplicate JSON key")
    return dict(pairs)


def need(condition, message):
    if not condition:
        raise ValueError(message)


def items(report, key, fields):
    """Return report[key] as a list of objects with string fields, or raise ValueError."""
    value = report.get(key)
    need(isinstance(value, list), f"{key} must be a list")
    for entry in value:
        need(isinstance(entry, dict), f"{key} entries must be objects")
        for field in fields:
            need(isinstance(entry.get(field), str) and entry[field].strip(), f"{key} entry needs a non-blank string {field}")
    return value


def index(entries, key, kind, errors):
    """Map key to entry (identity is case-insensitive), reporting duplicates instead of overwriting."""
    mapping = {}
    for entry in entries:
        name = norm(entry[key])
        if name in mapping:
            errors.append(f"duplicate {kind} {entry[key]}")
        else:
            mapping[name] = entry
    return mapping


def check_assessment(where, a, repo, criteria, sources, errors, warnings):
    verdict, basis = a.get("verdict"), a.get("basis")
    if verdict not in VERDICTS or basis not in BASES:
        errors.append(f"{where}: invalid verdict or basis")
        return None
    if basis == "unknown" and verdict != "Needs review":
        errors.append(f"{where}: unknown basis requires Needs review")
    cites = a.get("citations", [])
    if not isinstance(cites, list) or not all(isinstance(c, dict) for c in cites):
        errors.append(f"{where}: citations must be a list of objects")
        return verdict
    if basis == "documented" and not cites:
        errors.append(f"{where}: documented basis without citation")
    if len(cites) > MAX_CITATIONS:
        errors.append(f"{where}: more than {MAX_CITATIONS} citations")
    for c in cites:
        source = sources.get(norm(c.get("source")))
        excerpt = c.get("excerpt")
        if source is None:
            errors.append(f"{where}: citation names unknown source")
        elif norm(source["repo"]) != repo:
            errors.append(f"{where}: citation uses a source from another repository")
        elif not isinstance(excerpt, str) or not squash(excerpt) or squash(excerpt) not in squash(source.get("text", "")):
            errors.append(f"{where}: excerpt not found in source {c['source']}")
    if verdict == "Needs review" and criteria[norm(a["criterion"])]["required"]:
        warnings.append(f"{where}: required criterion needs review")
    return verdict


def check(report):
    errors, warnings = [], []
    raw = items(report, "criteria", ["id"])
    for c in raw:
        need(isinstance(c.get("required"), bool), "criteria entry needs a boolean required")
    criteria = index(raw, "id", "criterion", errors)
    sources = index(items(report, "sources", ["id", "repo"]), "id", "source", errors)
    raw_projects = items(report, "projects", ["repo"])
    need(isinstance(report.get("shortlist"), list), "shortlist must be a list")
    projects = index(raw_projects, "repo", "project", errors)
    if not criteria:
        errors.append("no criteria")
    status = {}
    for repo, project in projects.items():
        assessments = project.get("assessments", [])
        need(isinstance(assessments, list) and all(isinstance(a, dict) for a in assessments),
             "assessments must be a list of objects")
        seen = set()
        for a in assessments:
            cid = norm(a.get("criterion"))
            where = f"{project['repo']} / {a.get('criterion')}"
            if cid not in criteria:
                errors.append(f"{where}: unknown criterion")
                continue
            if cid in seen:
                errors.append(f"{where}: duplicate assessment")
                continue
            seen.add(cid)
            status[(repo, cid)] = check_assessment(where, a, repo, criteria, sources, errors, warnings)
        for cid in criteria.keys() - seen:
            errors.append(f"{project['repo']} / {criteria[cid]['id']}: missing assessment")
    listed = set()
    for item in report["shortlist"]:
        need(isinstance(item, dict), "shortlist entries must be objects")
        repo = norm(item.get("repo"))
        if repo in listed:
            errors.append(f"{repo}: shortlisted twice")
        listed.add(repo)
        if repo not in projects:
            errors.append(f"{repo}: shortlisted without assessment")
        tradeoffs = item.get("tradeoffs")
        if not (isinstance(tradeoffs, str) and tradeoffs.strip()):
            errors.append(f"{repo}: shortlist entry without tradeoffs")
        for cid, criterion in criteria.items():
            if criterion["required"] and status.get((repo, cid)) == "Does not match":
                errors.append(f"{repo} / {cid}: shortlisted despite failing a required criterion")
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def main(argv):
    try:
        report = json.loads(Path(argv[1]).read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
        need(isinstance(report, dict), "report must be an object")
        result = check(report)
    except (IndexError, OSError, ValueError, RecursionError, TypeError, KeyError, AttributeError) as exc:
        print(f"invalid input: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
