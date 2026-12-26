# syntax=docker/dockerfile:1
# sito masks secrets before text goes to Jev. Version and checksums are those of scripts/install-sito.sh.
FROM scratch AS sito-amd64
ADD --checksum=sha256:151214113c580b509aa3115a4bf1e34189d1eba4f66a8184979bc1522279f58c \
    https://github.com/kamilrybacki/sito/releases/download/v1.7.0/sito-x86_64-unknown-linux-musl.tar.gz /sito.tar.gz

FROM scratch AS sito-arm64
ADD --checksum=sha256:b6d070e037d00ccf21bfbb23b41eb2b8416b5e1f1333ba5b71bfdb0a4d887b82 \
    https://github.com/kamilrybacki/sito/releases/download/v1.7.0/sito-aarch64-unknown-linux-musl.tar.gz /sito.tar.gz

FROM sito-${TARGETARCH} AS sito

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.6.14 /uv /usr/local/bin/uv
COPY --from=sito /sito.tar.gz /tmp/

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src

RUN tar -xzf /tmp/sito.tar.gz -C /usr/local/bin --no-same-owner ./sito && \
    rm /tmp/sito.tar.gz && \
    sito --version && \
    uv pip install --system --no-cache . && \
    useradd --create-home --uid 10001 appuser

USER appuser
# KSTACK_MAIN_HOST has no default: the deployment must supply it (see README, Configuration).
ENV USE_JEV_HOST=0.0.0.0 \
    USE_JEV_PORT=8080 \
    PYTHONUNBUFFERED=1

EXPOSE 8080
CMD ["use-jev", "serve", "--transport", "http"]
