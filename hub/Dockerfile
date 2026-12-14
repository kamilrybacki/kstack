# kstack-hub reconcile loop. Build from the repo root:
#   docker build -f hub/Dockerfile .
# Keys, the inventory and the signing key are mounted at run time, never baked in.

# Stage 1: render the agent instruction files with rulesync (pinned in package-lock.json). Node
# lives only in this stage; the runtime image below carries just the rendered files.
FROM node:22.24.0-slim AS render
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund
COPY rulesync.jsonc ./
COPY .rulesync/rules/ .rulesync/rules/
COPY scripts/render-instructions.sh scripts/render-instructions.sh
RUN bash scripts/render-instructions.sh /render

# Stage 2: the python runtime.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client tini \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 kstack \
    && useradd --uid 10001 --gid 10001 --create-home --home-dir /home/kstack --shell /usr/sbin/nologin kstack

# The commit the copied tree comes from; CI passes --build-arg SOURCE_SHA=<sha>.
ARG SOURCE_SHA
ENV PYTHONUNBUFFERED=1 \
    KSTACK_HUB_SOURCE_SHA=${SOURCE_SHA} \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/kstack

WORKDIR /opt/kstack
# The bundle is rendered from this tree: scripts and hub, plus every root in
# hub/bundle.json and the hooks registry.
COPY scripts/ scripts/
COPY hub/ hub/
# hub/rendered/ (claude/CLAUDE.md, codex/AGENTS.md, pi/AGENTS.md) comes from the render stage only.
COPY --from=render /render/ hub/rendered/
COPY hooks/registry.json hooks/registry.json
COPY plugins/manifest.json plugins/manifest.json
COPY pi/extensions/ pi/extensions/
COPY opencode/agent/ opencode/agent/
COPY claude-home/ claude-home/
COPY splicedock/ splicedock/
# the canonical MCP server list the hub turns into managed.mcp (mcp.py reads it)
COPY .rulesync/mcp.jsonc .rulesync/mcp.jsonc

USER 10001:10001
# tini runs as PID 1: it reaps the ssh children reconcile spawns and forwards SIGTERM to serve.
ENTRYPOINT ["/usr/bin/tini", "--", "python3", "scripts/kstack-hub", "serve"]
