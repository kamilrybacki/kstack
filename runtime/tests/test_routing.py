import base64
from pathlib import Path

import pytest
from kstack_core.store import Store

from kstack.bridge import invoke
from kstack.dock import Dock, digest, manifest, verification_package, verify
from kstack.flows import answer, begin, blueprint, catalogue, drive, route
from tools.pack import build

ROOT = Path(__file__).resolve().parents[1]


class Client:
    def __init__(self):
        self.tools = {"beads__list": {}, "skills__list": {}}
        self.index = {
            k: "skill://" + k + "/SKILL.md" for k in (*catalogue()["skills"], "kstack")
        }
        self.calls = []

    def fetch(self, name, pin=None):
        self.calls.append(name)
        src = ROOT / "skills" / name
        data = {
            p.relative_to(src).as_posix(): p.read_bytes()
            for p in src.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        }
        if pin:
            assert pin == manifest(data)
        return data


def packet():
    uri = "skill://kplan/SKILL.md"
    raw = b"---\nname: kplan\n---\ntest"
    f = {
        "path": "SKILL.md",
        "encoding": "base64",
        "content": base64.b64encode(raw).decode(),
        "uri": uri,
        "size": len(raw),
        "digest": digest(raw),
    }
    return {
        "name": "kplan",
        "uri": uri,
        "bundleDigest": manifest({"SKILL.md": raw}),
        "fileCount": 1,
        "totalBytes": len(raw),
        "files": [f],
    }


@pytest.mark.parametrize(
    "case", ["duplicate", "missing", "path", "integrity", "uri", "pin"]
)
def test_verify(case):
    b = packet()
    uri = b["uri"]
    assert verify(b, "kplan", uri)
    if case == "duplicate":
        b["files"] *= 2
    if case == "missing":
        b["files"] = []
    if case == "path":
        b["files"][0]["path"] = "../x"
    if case == "integrity":
        b["files"][0]["digest"] = "bad"
    if case == "uri":
        b["files"][0]["uri"] = "skill://other/SKILL.md"
    with pytest.raises(ValueError):
        verify(b, "kplan", uri, "old" if case == "pin" else None)


def test_workspace_endpoint(monkeypatch):
    def rpc(self, method, params, response=True):
        assert self.headers["User-Agent"].startswith("kstack/")
        return {"protocolVersion": "2025-03-26", "tools": []}

    monkeypatch.setattr(Dock, "rpc", rpc)
    monkeypatch.setattr(Dock, "call", lambda *_: {"skills": []})
    base = "https://example.org/mcp?profile=workspace"
    monkeypatch.setenv("KSTACK_MCP_URL", base)
    assert Dock().url == base
    for suffix in ("&profile=other", "&token=bad", "#fragment", "%2Fpath"):
        monkeypatch.setenv("KSTACK_MCP_URL", base + suffix)
        with pytest.raises(ValueError, match="no fallback"):
            Dock()


def test_profile_denial(monkeypatch):
    monkeypatch.delenv("KSTACK_MCP_URL", raising=False)
    with pytest.raises(ValueError, match="no fallback"):
        Dock()
    d = Dock.__new__(Dock)
    d.index = {}
    with pytest.raises(ValueError, match="absent"):
        d.fetch("kplan")
    d.index = {"kplan": packet()["uri"]}
    d.tools = {"skills__bundle": {}}
    calls = []

    def deny(n, args):
        calls.append(n)
        raise ValueError("denied")

    d.call = deny
    with pytest.raises(ValueError, match="denied"):
        d.fetch("kplan")
    assert calls == ["skills__bundle"]


def test_catalogue(tmp_path):
    pins = build(ROOT / "skills", tmp_path / "pack")
    assert len(pins) == 92
    client = Client()
    pkg = verification_package(client)
    assert pkg.plan["name"] == "kverify"
    for name, item in catalogue()["skills"].items():
        assert route(name)["selected"] == [name]
        assert name in route(item["aliases"][0])["selected"]
        assert set(route(name)["steps"]) <= pins.keys()
        assert manifest(client.fetch(name)) == pins[name]


def test_flow(tmp_path):
    c = Client()
    db = Store(tmp_path / "flow")
    case = invoke(
        db, "kstack_case", {"run": "a", "goal": "zaimplementuj eksport"}, lambda: c
    )
    assert c.calls == ["kstack", "kplan"]
    assert "beads__list" in case["tools"]
    assert case["request"]["step"] == "kplan"
    assert invoke(
        db, "kstack_resource", {"run": "a", "path": "references/tracking.md"}, lambda: c
    )["text"]
    assert drive(db, "a", c)["request"] == case["request"]
    reply = {
        "request": case["request"],
        "status": "PASS",
        "evidence": "approved requirements",
    }
    answer(db, "a", reply)
    with pytest.raises(ValueError):
        answer(db, "a", reply)
    assert drive(db, "a", c)["request"]["step"] == "kimpact"


def test_custom(tmp_path):
    db = Store(tmp_path / "state")
    plan = blueprint({"steps": ["kplan"]})
    plan["steps"] += [
        {"id": "read", "type": "tool", "capability": "beads__list"},
        {"id": "approve", "type": "human"},
        {"id": "final", "type": "script", "run": "assert-pass"},
    ]
    begin(db, "a", "goal", plan)
    for step in ["kplan", "read", "approve"]:
        req = drive(db, "a", Client())["request"]
        assert req["step"] == step
        r = {"request": req, "status": "PASS", "evidence": "test"}
        if step == "approve":
            with pytest.raises(ValueError):
                answer(db, "a", r)
            r.update(approved=True, actor="tester")
        if step == "read":
            with pytest.raises(ValueError):
                answer(db, "a", r)
            r.update(tool="beads__list")
        answer(db, "a", r)
    assert drive(db, "a")["status"] == "COMPLETE"


def test_limits(tmp_path):
    db = Store(tmp_path / "state")
    begin(db, "a", "kverify")
    for outcome in ("READY", "STOP"):
        req = drive(db, "a", Client())["request"]
        with pytest.raises(ValueError):
            answer(
                db,
                "a",
                {
                    "request": req,
                    "status": "PASS",
                    "gate": {"action": "ACCEPT", "cross_provider_pass": False},
                    "simulation": False,
                    "evidence": "no review",
                },
            )
        assert (
            answer(db, "a", {"request": req, "status": "FAIL", "evidence": "same"})[
                "status"
            ]
            == outcome
        )


def test_read_only():
    assert "kimplement" not in route("tylko plan, zaimplementuj")["steps"]
    assert route("Przejrzyj kod bez zmian")["selected"] == ["kcode-review"]
    assert route("zaimplementuj i przygotuj PR")["steps"][-3:] == [
        "kverify",
        "kpr",
        "kretro",
    ]
    assert route("newsletter")["steps"] == [
        "kbrief",
        "kvoice",
        "knewsletter",
        "kedit",
        "kfactcheck",
    ]


def test_scout_route():
    assert route("kscout")["selected"] == ["kscout"]
    assert route("find a library for rate limiting")["selected"] == ["kscout"]
    assert route("zbadaj temat rynku")["selected"] == ["kresearch"]


def test_pstack_method_routes():
    assert route("kcorrect")["selected"] == ["kcorrect"]
    assert route("ten błąd się powtarza, popraw klasę błędów")["selected"] == ["kcorrect"]
    assert route("kno-prose")["selected"] == ["kno-prose"]
    assert route("zrób audyt instrukcji w AGENTS.md")["selected"] == ["kno-prose"]
    assert route("kverification-creator")["selected"] == ["kverification-creator"]
    assert route("potrzebny skill weryfikacji aplikacji")["selected"] == ["kverification-creator"]
    for plain in ("fix the class constructor in models.py", "shift left the bits"):
        assert not {"kcorrect", "kno-prose", "kverification-creator"} & set(route(plain)["selected"])
    for case, skill in {
        "Powtarza się ten błąd w co drugim PR, a zapisana reguła nic nie daje.": "kcorrect",
        "Zrób audyt instrukcji: AGENTS.md ma 400 linii, skróć je bez utraty skuteczności.": "kno-prose",
        "Potrzebuję skill weryfikacji, który odpali tę aplikację i sprawdzi każdą zmianę.": "kverification-creator",
    }.items():
        assert route(case)["selected"] == [skill]
