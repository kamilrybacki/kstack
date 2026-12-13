"""Run one explicitly supplied check. Emit a gate check fragment on stdout."""
import argparse
import json
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("revision")
    parser.add_argument("check_id")
    parser.add_argument("evidence", help="reference to the job or retained diagnostic log")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.command[:1] == ["--"]:
        args.command.pop(0)
    if not args.command or args.timeout <= 0:
        parser.error("provide a command and positive timeout")
    record = {"revision": args.revision, "evidence": args.evidence, "exit": None}
    try:
        result = subprocess.run(args.command, stdin=subprocess.DEVNULL, stdout=sys.stderr,
                                timeout=args.timeout, shell=False, check=False)
        record["exit"] = result.returncode
    except (OSError, subprocess.TimeoutExpired) as exc:
        record["error"] = type(exc).__name__
    print(json.dumps({args.check_id: record}, sort_keys=True))
    return 2 if record["exit"] is None else int(record["exit"] != 0)


if __name__ == "__main__":
    raise SystemExit(main())

