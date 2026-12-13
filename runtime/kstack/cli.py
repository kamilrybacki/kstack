"""JSON CLI for offline verification and Splicedock-backed cases."""

import argparse
import json
import os
import sqlite3
from pathlib import Path

from kstack_core.package import read
from kstack_core.store import Store

from . import engine


def summary(s):
    status = s["status"]
    unknown = status == "EXECUTING"
    return {
        "run": s["id"],
        "simulation": s["spec"].get("simulation", False),
        "status": "BLOCKED" if unknown else status,
        "reason": "uncertain script outcome" if unknown else s["reason"],
        "revision": s["revision"],
        "digest": s["digest"],
        "version": s["version"],
        "repairs": s["repairs"],
        "repairs_left": engine.remaining(s),
        "request": s["request"],
        "gate": s["gate"],
        "evidence": s["report"],
    }


def store(a):
    return Store(a.db or a.root.resolve() / ".kstack" / "runs" / "runtime.sqlite3")


def dispatch(a):
    root = a.root.resolve()
    if a.command in ("route", "flow", "advance", "next", "inspect"):
        from .flows import command

        return command(a)
    if a.command == "herdr":
        from .dock import Dock
        from .live import run

        client = Dock()
        token = os.environ.pop("KSTACK_MCP_TOKEN", None)
        try:
            return run(root, read(a.job), client)
        finally:
            if token is not None:
                os.environ["KSTACK_MCP_TOKEN"] = token
    if a.command == "discover":
        from .project import discover

        return discover(a.project.resolve())
    db = store(a)
    if a.command == "status":
        return summary(db.get(a.run))
    if a.command == "export":
        from .evidence import export

        return export(db.get(a.run), a.directory)
    if a.command == "replay":
        from .evidence import replay

        return replay(a.directory, a.digest)
    pkg = engine.package(root)
    if a.command == "plan":
        return {"digest": pkg.digest, "dependencies": pkg.dependencies, **pkg.plan}
    if a.command == "start":
        state = engine.start(db, a.run, pkg, a.candidate, read(a.spec))
    elif a.command == "repair":
        state = engine.repair(db, a.run, pkg)
    elif a.command == "resume":
        state = engine.resume(db, a.run, pkg, read(a.response))
    else:
        state = engine.advance(db, a.run, pkg)
    return summary(state)


def main():
    parser = argparse.ArgumentParser(prog="kstack")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--db", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve")
    sub.add_parser("route").add_argument("goal")
    for action in ("flow", "advance", "next", "inspect"):
        p = sub.add_parser(action)
        p.add_argument("run")
        if action == "flow":
            p.add_argument("goal")
            p.add_argument("--blueprint", type=Path)
            p.add_argument("--flags", type=Path)
        if action == "advance":
            p.add_argument("reply", type=Path)
    sub.add_parser("plan")
    sub.add_parser("discover").add_argument("project", type=Path)
    sub.add_parser("herdr").add_argument("job", type=Path)
    for action in (
        "start",
        "status",
        "continue",
        "resume",
        "repair",
        "export",
        "replay",
    ):
        p = sub.add_parser(action)
        if action != "replay":
            p.add_argument("run")
        if action == "start":
            p.add_argument("candidate", type=Path)
            p.add_argument("spec", type=Path)
        elif action == "resume":
            p.add_argument("response", type=Path)
        elif action in ("export", "replay"):
            p.add_argument("directory", type=Path)
            if action == "replay":
                p.add_argument("digest")
    args = parser.parse_args()
    if args.command == "serve":
        from .bridge import serve

        return serve(args.db or args.root.resolve() / ".kstack" / "flows.sqlite3")
    try:
        result = dispatch(args)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        sqlite3.Error,
    ) as exc:
        status = "BLOCKED"
        if args.command == "resume":
            try:
                if store(args).get(args.run)["status"] == "WAITING":
                    status = "REJECTED"
            except (OSError, sqlite3.Error, ValueError, KeyError):
                pass
        print(json.dumps({"status": status, "error": str(exc)}))
        return 2
    print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    return {"REPAIR": 1, "BLOCKED": 2, "STOP": 3}.get(result.get("status"), 0)


if __name__ == "__main__":
    raise SystemExit(main())
