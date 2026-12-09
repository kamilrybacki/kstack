"""CLI entrypoint for `use-jev` (MCP server + direct subcommands)."""

from __future__ import annotations

import argparse
import json
import sys

from . import host_route, kstack_config, model_route, sensitivity, server


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="use-jev", description="Typed Jev decision tools (MCP & CLI)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve = sub.add_parser("serve", help="Run the MCP server")
    serve.add_argument("--transport", choices=["http", "stdio"], default="http")

    cm = sub.add_parser("choose-model", help="Choose provider/model/tier for a task")
    cm.add_argument("task", nargs="+")
    cm.add_argument("--file", action="append", default=[])

    ch = sub.add_parser("choose-host", help="Choose execution host (main host vs laptop)")
    ch.add_argument("task", nargs="+")
    ch.add_argument("--file", action="append", default=[])
    ch.add_argument("--current-host", default="laptop")

    rt = sub.add_parser("route-task", help="Batched model + host + sensitivity routing")
    rt.add_argument("task", nargs="+")
    rt.add_argument("--file", action="append", default=[])
    rt.add_argument("--current-host", default="laptop")

    cs = sub.add_parser("classify-sensitivity", help="Classify sensitivity (open/standard/restricted)")
    cs.add_argument("task", nargs="+")
    cs.add_argument("--file", action="append", default=[])
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.cmd == "serve":
        if args.transport == "stdio":
            server.run_stdio()
        else:
            server.run_http()
        return 0
    task = " ".join(args.task).strip()
    try:
        if args.cmd == "choose-model":
            res = model_route.choose_model(task, files=args.file)
        elif args.cmd == "choose-host":
            res = host_route.choose_host(task, files=args.file, current_host=args.current_host)
        elif args.cmd == "route-task":
            res = model_route.route_task(task, files=args.file, current_host=args.current_host)
        else:
            res = sensitivity.classify(task, files=args.file)
    except kstack_config.ConfigError as exc:
        print(f"use-jev: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
