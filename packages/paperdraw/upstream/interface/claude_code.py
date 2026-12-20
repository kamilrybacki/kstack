"""claude_code: one turn of a conversation with Claude Code, on a subscription or on an API key, whichever the program is signed in with."""
import json
import subprocess
import time

PROGRAM = "claude"
MODEL = "opus"
PRINTS = True          # an artist may run the print command itself
IMAGES = False         # no tool that generates images
PLACES = 4             # conversations at the same time


def turn(text, folder, system=None, session=None, images=(), read=(), write=(), commands=(), helper=False, effort="high", timeout=2700, log=None):
    tools = "Bash,Read,Write,Edit" if write or helper else "Read"
    rules = ["Read"] if helper else [f"Read(/{p}/**)" if p.is_dir() else f"Read(/{p})" for p in (folder, *read, *images)]
    rules += ["Bash"] if helper else [f"Bash({c} *)" for c in commands]
    rules += [f"{tool}(/{p}/**)" for p in write for tool in ("Write", "Edit")]
    if images:
        text = "Open these pictures with the Read tool and look at each closely: " + ", ".join(map(str, images)) + ".\n\n" + text
    cmd = [PROGRAM, "-p", "--model", MODEL, "--effort", effort, "--output-format", "json", "--strict-mcp-config", "--safe-mode",
           "--permission-mode", "dontAsk", "--permission-prompts", "none", "--tools", tools,
           "--allowedTools", *rules, "--disallowedTools", "Read(**/.env)", "Read(**/.env.*)"]
    cmd += ["--resume", session] if session else ["--system-prompt", system or "You help the authors of a research paper."]
    start = time.time()
    p = subprocess.run(cmd, input=text, capture_output=True, text=True, cwd=folder, timeout=timeout)
    if log:
        log.write_text(p.stdout + p.stderr)
    try:
        d = json.loads(p.stdout)
    except ValueError:
        raise RuntimeError(f"no answer (exit {p.returncode}) {(p.stderr or p.stdout)[-300:]}") from None
    if d.get("is_error") or not (d.get("result") or "").strip():
        raise RuntimeError(str(d.get("result"))[:300])
    u = d.get("usage") or {}
    return {"text": d["result"].strip(), "session": d["session_id"], "seconds": round(time.time() - start), "turns": d.get("num_turns"),
            "in": sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")), "out": u.get("output_tokens")}
