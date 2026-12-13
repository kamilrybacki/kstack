"""Check and replay a sanitized JSON transcript. No dynamic tool dispatch."""
import argparse
import hashlib
import json
from pathlib import Path


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def decode(data):
    value = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    json.dumps(value, allow_nan=False)
    return value


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def validate(doc):
    check(isinstance(doc, dict) and type(doc.get("version")) is int
          and doc["version"] == 1, "invalid version")
    for field in ("run", "revision", "environment"):
        check(isinstance(doc.get(field), str) and doc[field].strip(), "missing " + field)
    for field in ("versions", "contract", "outcome"):
        check(isinstance(doc.get(field), dict) and doc[field], "missing " + field)
    check(isinstance(doc.get("calls"), list), "missing calls")
    for index, call in enumerate(doc["calls"]):
        check(isinstance(call, dict) and "response" in call, f"missing fixture {index}")
        req = call.get("request")
        check(isinstance(req, dict) and isinstance(req.get("tool"), str)
              and req["tool"].strip() and isinstance(req.get("args"), dict),
              f"invalid request {index}")


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("seal", "replay"):
        sub = commands.add_parser(name)
        sub.add_argument("capsule", type=Path)
        if name == "replay":
            sub.add_argument("digest")
            sub.add_argument("requests", type=Path)
    args = parser.parse_args()
    try:
        data = args.capsule.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if args.action == "replay":
            check(args.digest.removeprefix("sha256:") == digest, "digest mismatch")
        doc = decode(data)
        validate(doc)
        if args.action == "seal":
            print("sha256:" + digest)
            return
        requests = decode(args.requests.read_bytes())
        calls = doc["calls"]
        check(isinstance(requests, list), "expected request list")
        for i, (request, call) in enumerate(zip(requests, calls)):
            check(json.dumps(request, sort_keys=True) == json.dumps(call["request"], sort_keys=True),
                  f"divergence at call {i}")
        check(len(requests) == len(calls), f"length mismatch at call {min(len(requests), len(calls))}")
        print(json.dumps({"run": doc["run"], "revision": doc["revision"], "outcome": doc["outcome"],
                          "responses": [call["response"] for call in calls]}, sort_keys=True))
    except (OSError, ValueError, RecursionError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

