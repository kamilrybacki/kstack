# kstack-hub reconcile loop. Build from the repo root:
#   docker build -f hub/Dockerfile .
# Keys, the inventory and the signing key are mounted at run time, never baked in.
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
COPY hooks/registry.json hooks/registry.json
COPY plugins/manifest.json plugins/manifest.json
COPY pi/extensions/ pi/extensions/
COPY claude-home/ claude-home/

USER 10001:10001
# tini runs as PID 1: it reaps the ssh children reconcile spawns and forwards SIGTERM to serve.
ENTRYPOINT ["/usr/bin/tini", "--", "python3", "scripts/kstack-hub", "serve"]
