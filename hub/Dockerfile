# kstack-hub reconcile loop. Build from the repo root:
#   docker build -f hub/Dockerfile .
# Keys, the inventory and the signing key are mounted at run time, never baked in.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --user-group --create-home --home-dir /home/kstack --shell /usr/sbin/nologin kstack

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/kstack

WORKDIR /opt/kstack
# The bundle is rendered from this tree: scripts and hub, plus every root in
# hub/bundle.json and the hooks registry.
COPY scripts/ scripts/
COPY hub/ hub/
COPY hooks/registry.json hooks/registry.json
COPY skills/ skills/
COPY pi/extensions/ pi/extensions/

USER 10001:10001
ENTRYPOINT ["python3", "scripts/kstack-hub", "serve"]
