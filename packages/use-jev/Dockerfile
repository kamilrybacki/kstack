# syntax=docker/dockerfile:1
# sito masks secrets before text goes to Jev. Version and checksums are those of scripts/install-sito.sh.
FROM scratch AS sito-amd64
ADD --checksum=sha256:ef702c1daf7766b97abf770ec475400de015aa0916742508c5955bf51271796b \
    https://github.com/kamilrybacki/sito/releases/download/v1.5.0/sito-x86_64-unknown-linux-musl.tar.gz /sito.tar.gz

FROM scratch AS sito-arm64
ADD --checksum=sha256:5f821d132de230dd0feee583679d08e2f1ee082a92ee176bf2f08e588c6de822 \
    https://github.com/kamilrybacki/sito/releases/download/v1.5.0/sito-aarch64-unknown-linux-musl.tar.gz /sito.tar.gz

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
