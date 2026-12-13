"""Small stdio MCP interface for agents. The host owns tool execution."""

import base64
import sqlite3
import sys

from kstack_core.package import decode, encode, require
from kstack_core.store import Store

from .dock import Dock
from .flows import answer, drive, start_case

INSTRUCTIONS = """Start a kstack task with kstack_case before action. Use kstack_find for profile tools and the connected Splicedock server to invoke the exact tool. Do not fetch skills via Git, shell, local folders, another server or public URLs. Use kstack_resource for verified supporting files. Follow one returned instruction at a time. Submit evidence with kstack_step and continue automatically until COMPLETE or blocked. For a human step wait for an attributable decision. Never self-approve or treat inferred steps as permission to act."""


def tool(name, desc, **fields):
    return {
        "name": "kstack_" + name,
        "description": desc,
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {k: {"type": v} for k, v in fields.items()},
            "required": list(fields),
        },
    }


TOOLS = [
    tool(
        "case",
        "Start a new case with a unique run ID and the user's goal. Returns the first verified skill.",
        run="string",
        goal="string",
    ),
    tool(
        "next",
        "Recover a pending request without submitting or executing it.",
        run="string",
    ),
    tool(
        "step",
        "Submit reply with the exact request, status PASS/FAIL/UNKNOWN/DENIED and evidence. Include actor and approved for human, tool for tool, gate and simulation for kverify.",
        run="string",
        reply="object",
    ),
    tool(
        "find",
        "Search active Splicedock tool names and descriptions. Use an exact name to retrieve its input schema.",
        query="string",
    ),
    tool(
        "resource",
        "Retrieve a named file of the current verified skill using its pinned bundle.",
        run="string",
        path="string",
    ),
]


def invoke(db, name, args, factory=Dock):
    if name == "kstack_find":
        client = factory()
        q = args["query"].strip().casefold()
        if q in client.tools:
            return client.tools[q]
        return {
            "tools": [
                n
                for n, t in client.tools.items()
                if q in (n + " " + t.get("description", "")[:300]).casefold()
            ]
        }
    run = args["run"]
    if name == "kstack_case":
        return start_case(db, run, args["goal"], factory())
    if name == "kstack_step":
        result = answer(db, run, args["reply"])
        if result["status"] != "READY":
            return result
        return drive(db, run, factory())
    if name == "kstack_next":
        return drive(db, run, factory())
    if name == "kstack_resource":
        state = db.get(run)
        req = state["request"]
        require(
            state["status"] == "WAITING" and req["type"] == "agent", "no pending skill"
        )
        cap = req["capability"]
        files = factory().fetch(cap, state["pins"][cap])
        data = files[args["path"]]
        try:
            return {"text": data.decode()}
        except UnicodeDecodeError:
            return {"base64": base64.b64encode(data).decode()}
    raise ValueError("unknown capability")


def respond(db, msg):
    method = msg["method"]
    if method == "initialize":
        return {
            "protocolVersion": msg["params"]["protocolVersion"],
            "serverInfo": {"name": "kstack", "version": "1.0.0"},
            "capabilities": {"tools": {}},
            "instructions": INSTRUCTIONS,
        }
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "ping":
        return {}
    require(method == "tools/call", "unknown method")
    params = msg["params"]
    try:
        result = invoke(db, params["name"], params.get("arguments", {}))
        return {
            "content": [{"type": "text", "text": encode(result).decode()}],
            "isError": result.get("status") in ("BLOCKED", "STOP"),
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        return {
            "content": [{"type": "text", "text": "BLOCKED: " + str(e)[:250]}],
            "isError": True,
        }


def serve(path):
    db = Store(path)
    for line in sys.stdin.buffer:
        obj = {"jsonrpc": "2.0", "id": None}
        try:
            msg = decode(line)
            if "id" not in msg:
                continue
            obj["id"] = msg["id"]
            obj["result"] = respond(db, msg)
        except (
            ValueError,
            TypeError,
            KeyError,
            OSError,
            AttributeError,
            sqlite3.Error,
        ):
            obj["error"] = {
                "code": -32603,
                "message": "Request failed. Inspect the run before retrying.",
            }
        print(encode(obj).decode(), flush=True)
