"""Policy-driven handoffs. Only a host may execute capabilities or attest outcomes."""

import re
import secrets
from pathlib import Path

from kstack_core.package import decode, encode, read, require, sha

from schemas.validate import validate

from .dock import Dock, manifest


def catalogue():
    return read(Path(__file__).with_name("routes.json"))


def route(text, spec=None):
    if spec is None:
        spec = catalogue()
    text = text.casefold()
    names = spec["skills"]
    explicit = re.findall(r"(?<![\w-])k[a-z0-9-]+(?![\w-])", text)
    selected = list(dict.fromkeys(n for n in explicit if n in names))
    if not selected:
        matches = []
        for n, d in names.items():
            for alias in d["aliases"]:
                m = re.search(r"(?<!\w)" + re.escape(alias), text)
                if m:
                    matches.append((m.start(), -len(alias), n))
        end = -1
        for start, size, n in sorted(matches):
            if start >= end:
                end = start - size
                if n not in selected:
                    selected.append(n)
    if not selected:
        selected = ["kdiscovery"]
    if re.search(r"\b(tylko plan|plan only|bez implementacji)\b", text):
        selected = ["kplan"]
    elif re.search(r"\b(bez zmian|read.only|bez edycji)\b", text):
        selected = [
            n
            for n in selected
            if n
            not in (
                "kimplement",
                "krepair",
                "kmerge",
                "kcommit",
                "krelease",
                "kmigration",
                "krefactor",
                "kpromote",
            )
        ] or ["kimpact"]
    order = []
    for n in selected:
        order.extend(names[n]["before"] + [n])
    after = []
    for n in selected:
        after.extend(names[n]["after"])
    order = list(dict.fromkeys(order + after))
    if any(
        n in order
        for n in ("kimplement", "krepair", "krefactor", "kmigration", "kmerge")
    ):
        final = [n for n in order if n in ("kcommit", "kpr", "kship", "krelease")]
        order = [
            n for n in order if n not in (*final, "kverify", "kretro", "ktest")
        ] + ["ktest", "kverify", *final, "kretro"]
    return {"selected": selected, "steps": order, "source": "splicedock"}


def blueprint(route_plan):
    return {
        "kind": "blueprint",
        "schema_version": 1,
        "package_version": "1.0.0",
        "name": "auto",
        "limits": {"max_repairs": 2, "stop_on_no_progress": True},
        "steps": [
            {"id": n, "type": "agent", "capability": n} for n in route_plan["steps"]
        ],
    }


def begin(db, run, goal, plan=None, flags=None):
    require(isinstance(run, str) and run.strip() and goal.strip(), "empty run or goal")
    if plan is None:
        plan = blueprint(route(goal))
    require(not validate("blueprint", plan), "invalid blueprint")
    flags = flags or {}
    steps = []
    for step in plan["steps"]:
        if "when" in step:
            enabled = flags.get(step["when"])
            require(type(enabled) is bool, "condition needs an explicit boolean")
            if not enabled:
                continue
        if step["type"] == "script":
            require(
                step["run"] in ("assert-pass", "assert-distinct"), "unregistered script"
            )
        steps.append(step)
    require(steps, "no active steps")
    state = {
        "id": run,
        "goal": goal,
        "plan": plan,
        "steps": steps,
        "index": 0,
        "events": [],
        "status": "READY",
        "pins": {},
        "attempt": 0,
    }
    db.start(state)


def next_step(db, run, dock=None):
    state = db.get(run)
    if state["status"] in ("BLOCKED", "STOP", "COMPLETE"):
        return state
    step = state["steps"][state["index"]]
    kind = step["type"]
    cap = step.get("capability")
    result = {}
    if kind in ("agent", "tool"):
        client = dock or Dock()
        if kind == "tool":
            require(cap in client.tools, "required tool unavailable: " + cap)
            result["tool"] = client.tools[cap]
        else:
            files = client.fetch(cap, state["pins"].get(cap))
            result = {
                "instruction": files["SKILL.md"].decode(),
                "digest": manifest(files),
                "uri": client.index[cap],
                "resources": list(files),
                "tools": related_tools(client, cap, state["goal"]),
            }
    with db.change(run) as s:
        require(s == state, "concurrent transition")
        if kind == "script":
            results = {e["step"]: e for e in s["events"]}
            refs = step.get("inputs") or list(results)
            good = bool(refs) and all(
                results.get(k, {}).get("status") == "PASS" for k in refs
            )
            if step["run"] == "assert-distinct":
                ids = [results.get(k, {}).get("provider") for k in refs]
                good = (
                    good
                    and len(ids) > 1
                    and all(isinstance(x, str) and x.strip() for x in ids)
                    and len({x.strip().casefold() for x in ids}) == len(ids)
                )
            s["events"].append(
                {
                    "step": step["id"],
                    "status": "PASS" if good else "FAIL",
                    "evidence": refs,
                }
            )
            if good:
                s["index"] += 1
            else:
                s["status"] = "BLOCKED"
            if s["index"] == len(s["steps"]):
                s["status"] = "COMPLETE"
            return {"status": s["status"], "events": s["events"]}
        if kind == "agent":
            s["pins"][cap] = result["digest"]
        if s["status"] == "READY":
            s["request"] = {
                "run": run,
                "step": step["id"],
                "type": kind,
                "capability": cap,
                "attempt": s["attempt"],
                "token": secrets.token_hex(16),
                "binding": sha(encode([s["plan"], s["goal"], result])),
            }
            s["status"] = "WAITING"
        require(
            s["request"]["binding"] == sha(encode([s["plan"], s["goal"], result])),
            "profile changed",
        )
        return {
            "status": "WAITING",
            "request": s["request"],
            "goal": s["goal"],
            "history": s["events"],
            **result,
        }


def answer(db, run, reply):
    with db.change(run) as s:
        require(
            s["status"] == "WAITING"
            and encode(reply["request"]) == encode(s["request"]),
            "stale response",
        )
        status = reply["status"]
        evidence = reply["evidence"]
        require(
            status in ("PASS", "FAIL", "UNKNOWN", "DENIED")
            and isinstance(evidence, str)
            and evidence.strip(),
            "missing outcome",
        )
        req = s.pop("request")
        if status == "PASS":
            if req["type"] == "human":
                require(
                    reply.get("approved") is True and reply.get("actor"),
                    "human approval required",
                )
            if req["type"] == "tool":
                require(reply.get("tool") == req["capability"], "wrong tool")
            if req["capability"] == "kverify":
                gate = reply["gate"]
                require(
                    gate["action"] == "ACCEPT"
                    and gate["cross_provider_pass"] is True
                    and reply["simulation"] is False,
                    "missing independent gate",
                )
        event = {
            "step": req["step"],
            "status": status,
            "evidence": evidence,
            "provider": reply.get("provider"),
            "actor": reply.get("actor"),
            "attempt": s["attempt"],
            "receipt": sha(encode(reply)),
        }
        prior = s["events"][-1] if s["events"] else {}
        s["events"].append(event)
        if status == "PASS":
            s["index"] += 1
            s["attempt"] = 0
            s["status"] = "COMPLETE" if s["index"] == len(s["steps"]) else "READY"
        elif status == "FAIL" and req["type"] == "agent":
            if s["attempt"] >= s["plan"]["limits"]["max_repairs"] or (
                s["attempt"] and prior.get("evidence") == evidence
            ):
                s["status"] = "STOP"
            else:
                s["status"] = "READY"
                s["attempt"] += 1
        else:
            s["status"] = "BLOCKED"
        return {"run": run, "status": s["status"], "event": event}


def related_tools(client, skill, goal):
    keywords = {
        "kplan": "beads tracker",
        "kdispatch": "herdr jev",
        "kparallel": "herdr",
        "kpr": "gh",
        "kknowledge": "openviking",
        "kresearch": "openviking context7",
        "kperf": "grafana",
        "kbenchmark": "compool",
        "kcontext": "openviking",
        "kretro": "openviking beads",
        "kimpact": "graft",
        "kverify": "beads",
        "kdocs": "context7",
        "kdebug": "grafana",
    }
    words = set(
        re.findall(r"[a-z0-9]{3,}", goal.lower() + " " + keywords.get(skill, ""))
    )
    return sorted(
        n
        for n in client.tools
        if n.startswith(("skills__", "code_mode__")) or set(n.split("__")) & words
    )


def start_case(db, run, goal, client, plan=None, flags=None):
    files = client.fetch("kstack")
    if plan is None:
        spec = decode(files["routes.json"])
        require(spec["version"] == 1, "unsupported routes")
        plan = blueprint(route(goal, spec))
    begin(db, run, goal, plan, flags)
    result = drive(db, run, client)
    result["entry"] = files["SKILL.md"].decode()
    result["entry_digest"] = manifest(files)
    return result


def drive(db, run, client=None):
    for _ in range(101):
        result = next_step(db, run, client)
        if result["status"] != "READY":
            return result
    raise ValueError("step limit")


def command(a):
    from kstack_core.store import Store

    db = Store(a.db or a.root.resolve() / ".kstack" / "flows.sqlite3")
    if a.command == "route":
        return route(a.goal)
    if a.command == "flow":
        return start_case(
            db,
            a.run,
            a.goal,
            Dock(),
            read(a.blueprint) if a.blueprint else None,
            read(a.flags) if a.flags else None,
        )
    if a.command == "advance":
        outcome = answer(db, a.run, read(a.reply))
        if outcome["status"] != "READY":
            return outcome
    if a.command == "inspect":
        return db.get(a.run)
    return drive(db, a.run)
