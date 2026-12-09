"""FastMCP server exposing typed Jev decision tools (prefixed `use_jev__*` via Splicedock)."""

from __future__ import annotations

import json
import os
from typing import Any

from mcp.server.fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import client, context_select, host_route, model_route, sensitivity
from .redact import redact


def _listen_port() -> int:
    for key in ("USE_JEV_LISTEN_PORT", "PORT", "USE_JEV_PORT"):
        val = os.environ.get(key, "").strip()
        if val.isdigit():
            return int(val)
    return 8080


mcp = FastMCP(
    "use-jev",
    stateless_http=True,
    json_response=True,
    host=os.environ.get("USE_JEV_LISTEN_HOST", "0.0.0.0"),
    port=_listen_port(),
)


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(_request: Request) -> JSONResponse:
    return JSONResponse({"ok": True, "service": "use-jev"})


@mcp.tool()
def choose_model(
    task: str,
    files: list[str] | None = None,
    deliverable: str = "unknown",
    scope: str = "unknown",
    history: str = "none",
    budget_pressure: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Choose the best agent provider/model/effort tier for a task using Jev.

    Evaluates role (answer/design/implement/review/mechanical), criticality, and
    data sensitivity, optionally factoring in subscription budget pressure
    (0=on pace, 1=tight, 2=over, 3=burning per provider: claude, codex, opencode).
    """
    return model_route.choose_model(
        task,
        files=files,
        deliverable=deliverable,
        scope=scope,
        history=history,
        budget_pressure=budget_pressure,
    )


@mcp.tool()
def choose_host(
    task: str,
    files: list[str] | None = None,
    current_host: str = "laptop",
) -> dict[str, Any]:
    """Decide whether a task should execute on the homelab Linux host (`KSTACK_MAIN_HOST`) or `laptop` (Windows).

    Returns target `host`, whether it requires remote execution (`remote`), the
    Herdr launch prefix (`hc run --bg` vs `hc run --bg --on <main host>`), and probabilities.
    """
    return host_route.choose_host(task, files=files, current_host=current_host)


@mcp.tool()
def route_task(
    task: str,
    files: list[str] | None = None,
    current_host: str = "laptop",
    deliverable: str = "unknown",
    scope: str = "unknown",
    history: str = "none",
    budget_pressure: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Batched 1-shot routing: decides model, execution host (laptop vs the homelab main host), and sensitivity in one Jev call.

    Prefer this over calling choose_model + choose_host separately when dispatching a task via Herdr.
    Returns `target`, `fallback`, `review`, `escalate`, `host`, `host_routing`, `herdr_command` (template launch, no model), `agent_argv` and `herdr_command_routed` (raw argv with the routed model and effort; the caller must supply the env the template sets).
    """
    return model_route.route_task(
        task,
        files=files,
        current_host=current_host,
        deliverable=deliverable,
        scope=scope,
        history=history,
        budget_pressure=budget_pressure,
    )


@mcp.tool()
def classify_sensitivity(
    task: str,
    files: list[str] | None = None,
    min_confidence: float = 0.6,
) -> dict[str, Any]:
    """Classify data sensitivity of a task and file paths: `open`, `standard`, or `restricted` (fail-closed)."""
    return sensitivity.classify(task, files=files, min_confidence=min_confidence)


@mcp.tool()
def select_context(
    prompt: str,
    fragments: list[dict[str, str]],
    threshold: float = 0.65,
) -> dict[str, Any]:
    """Select which conditional context fragments (`[{id, when, content?}]`) apply to a prompt via batched Jev `noul`."""
    return context_select.select_context(prompt, fragments, threshold=threshold)


@mcp.tool()
def ask(
    state: str | dict[str, Any],
    questions: dict[str, Any],
    model: str | None = None,
) -> dict[str, Any]:
    """Low-level escape hatch: ask Jev custom typed questions (`choice`, `score`, `noul`) with automatic secret redaction."""
    scrubbed = redact(state) if isinstance(state, str) else json.loads(redact(json.dumps(state)))
    try:
        answers = client.ask(scrubbed, questions, model=model)
    except client.JevError as exc:
        return {"error": str(exc), "answers": {}}
    return {"answers": answers}


def run_http() -> None:
    mcp.run(transport="streamable-http")


def run_stdio() -> None:
    mcp.run(transport="stdio")
