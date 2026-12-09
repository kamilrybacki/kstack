FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.6.14 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src

RUN uv pip install --system --no-cache . && \
    useradd --create-home --uid 10001 appuser

USER appuser
# KSTACK_MAIN_HOST has no default: the deployment must supply it (see README, Configuration).
ENV USE_JEV_HOST=0.0.0.0 \
    USE_JEV_PORT=8080 \
    PYTHONUNBUFFERED=1

EXPOSE 8080
CMD ["use-jev", "serve", "--transport", "http"]
