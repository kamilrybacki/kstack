"""Read-only skill transport. No repository or implicit cache fallback."""

import base64
import json
import os
import re
import urllib.request
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote, urlsplit

import yaml
from kstack_core.package import decode, require, sha


def digest(data):
    return "sha256:" + sha(data)


def manifest(files):
    pairs = sorted(
        ((p, digest(v)) for p, v in files.items()),
        key=lambda x: x[0].encode("utf-16be"),
    )
    return digest(json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).encode())


def verify(bundle, name, uri, pin=None):
    require(
        bundle["name"] == name
        and bundle["uri"] == uri
        and uri.startswith("skill://")
        and uri.endswith("/SKILL.md"),
        "wrong skill",
    )
    files = {}
    for f in bundle["files"]:
        path = f["path"]
        require(
            path
            and not path.startswith("/")
            and not set(path.split("/")) & {"", ".", ".."}
            and all(x == x.rstrip(". ") for x in path.split("/"))
            and not re.search(r"[:\\\x00-\x1f]", path)
            and path not in files,
            "unsafe or duplicate resource",
        )
        require(
            unquote(f["uri"]) == unquote(uri[:-8]) + path and f["encoding"] == "base64",
            "foreign resource",
        )
        raw = base64.b64decode(f["content"], validate=True)
        require(
            len(raw) == f["size"] and digest(raw) == f["digest"], "file digest mismatch"
        )
        files[path] = raw
    require(
        len(files) == bundle["fileCount"]
        and sum(map(len, files.values())) == bundle["totalBytes"],
        "incomplete skill",
    )
    require(
        manifest(files) == bundle["bundleDigest"]
        and (pin is None or pin == bundle["bundleDigest"]),
        "bundle digest mismatch",
    )
    text = files["SKILL.md"].decode("utf-8-sig")
    try:
        meta = yaml.safe_load(text.split("---", 2)[1])
    except (yaml.YAMLError, IndexError) as e:
        raise ValueError("invalid skill metadata") from e
    require(isinstance(meta, dict) and meta.get("name") == name, "skill name mismatch")
    return files


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("MCP redirect refused")


class Dock:
    def __init__(self):
        self.url = os.environ.get("KSTACK_MCP_URL", "")
        u = urlsplit(self.url)
        require(
            u.hostname
            and not u.username
            and not u.password
            and not u.fragment
            and (not u.query or re.fullmatch(r"profile=[A-Za-z0-9_.-]+", u.query))
            and (
                u.scheme == "https"
                or (
                    u.scheme == "http"
                    and u.hostname in ("localhost", "127.0.0.1", "::1")
                )
            ),
            "configure KSTACK_MCP_URL for Splicedock; no fallback",
        )
        self.headers = {
            "User-Agent": "kstack/0.1.0 (Splicedock MCP client)",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if os.getenv("KSTACK_MCP_TOKEN"):
            self.headers["Authorization"] = "Bearer " + os.environ["KSTACK_MCP_TOKEN"]
        self.seq = 0
        init = self.rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "kstack", "version": "1.0"},
            },
        )
        self.headers["MCP-Protocol-Version"] = init["protocolVersion"]
        self.rpc("notifications/initialized", {}, False)
        self.tools = {}
        cursor = None
        for _ in range(50):
            page = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
            self.tools.update({t["name"]: t for t in page["tools"]})
            cursor = page.get("nextCursor")
            if not cursor:
                break
        require(not cursor, "truncated MCP inventory")
        skills = self.call("skills__list", {})["skills"]
        self.index = {s["name"]: s["uri"] for s in skills}
        require(len(self.index) == len(skills), "ambiguous profile")

    def rpc(self, method, params, response=True):
        self.seq += 1
        data = {"jsonrpc": "2.0", "method": method, "params": params}
        if response:
            data["id"] = self.seq
        req = urllib.request.Request(self.url, json.dumps(data).encode(), self.headers)
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=45) as r:
            if r.headers.get("Mcp-Session-Id"):
                self.headers["Mcp-Session-Id"] = r.headers["Mcp-Session-Id"]
            if not response:
                return None
            if r.headers.get_content_type() == "text/event-stream":
                for line in r:
                    if line.startswith(b"data:"):
                        msg = decode(line[5:])
                        if msg.get("id") == self.seq:
                            break
                else:
                    raise ValueError("empty MCP stream")
            else:
                msg = decode(r.read())
        require(
            msg.get("id") == self.seq and "result" in msg,
            "MCP request failed: " + method,
        )
        return msg["result"]

    def call(self, name, args):
        require(name in self.tools, "missing profile tool " + name)
        r = self.rpc("tools/call", {"name": name, "arguments": args})
        if r.get("isError"):
            if name == "skills__bundle" and re.search(
                r"too large|too_large|maxResponseBytes|exceeds .*limit",
                str(r),
                re.IGNORECASE,
            ):
                raise OverflowError
            raise ValueError("Splicedock denied or failed " + name)
        return r.get("structuredContent") or decode(r["content"][0]["text"])

    def fetch(self, name, pin=None):
        require(name in self.index, "skill absent from Splicedock profile: " + name)
        uri = self.index[name]
        if "skills__bundle" in self.tools:
            try:
                payload = self.call("skills__bundle", {"uri": uri})
                return verify(payload, name, uri, pin)
            except OverflowError:
                pass
        doc = self.call("skills__get", {"uri": uri})
        rows = []
        for item in doc["resources"]:
            f = self.call("skills__read", {"uri": item["uri"]})
            require(
                f["bundleDigest"] == doc["bundleDigest"]
                and all(f[k] == item[k] for k in ("uri", "size", "digest")),
                "mixed resources",
            )
            rows.append({**f, "path": unquote(f["uri"][len(uri) - 8 :])})
        return verify(
            {
                "name": name,
                "uri": uri,
                "files": rows,
                "fileCount": len(rows),
                "totalBytes": sum(x["size"] for x in rows),
                "bundleDigest": doc["bundleDigest"],
            },
            name,
            uri,
            pin,
        )


def verification_package(client):
    """Stage verified MCP bytes only for the existing immutable package loader."""
    from . import engine

    with TemporaryDirectory() as work:
        root = Path(work)
        for name in ("kverify", "kperf"):
            for path, data in client.fetch(name).items():
                target = root / "skills" / name / path
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as f:
                    f.write(data)
        (root / "kstack.lock").write_text(
            json.dumps(
                {
                    "kind": "kstack-lock",
                    "schema_version": 1,
                    "provider": "local",
                    "pinned": True,
                    "package": {
                        "name": "kverify",
                        "version": "1.0.0",
                        "digest": engine.DIGEST,
                    },
                }
            )
        )
        return engine.package(root)
