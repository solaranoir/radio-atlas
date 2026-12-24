# syntax=docker/dockerfile:1.7
# Production multi-stage Dockerfile for SolaraSphere: Radio Atlas backend
# Default final target: `runtime` (minimal, non-root, production dependencies only).
# Test/loadtest compose files use `--target dev`.

FROM python:3.12.16-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /code


FROM base AS builder

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml /code/pyproject.toml
COPY app /code/app

RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --upgrade pip \
    && python -m pip install .


FROM builder AS dev

RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install -e ".[dev]"

COPY alembic.ini /code/alembic.ini
COPY migrations /code/migrations
COPY scripts /code/scripts
RUN chmod +x /code/scripts/*.sh

EXPOSE 8000
CMD ["/code/scripts/start-api.sh"]


FROM builder AS prod-venv

# Strip build/package-manager tooling and Python bytecode caches before copying into runtime.
RUN python -m pip uninstall -y pip setuptools wheel 2>/dev/null || true \
    && find /opt/venv -type d -name "__pycache__" -exec rm -rf {} + \
    && find /opt/venv -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete


FROM base AS runtime

ARG BUILD_VERSION=0.1.0
ARG GIT_SHA=dev
ARG BUILD_TIME=unknown

ENV PATH="/opt/venv/bin:$PATH" \
    RADIO_ATLAS_BUILD_VERSION=${BUILD_VERSION} \
    RADIO_ATLAS_GIT_SHA=${GIT_SHA} \
    RADIO_ATLAS_BUILD_TIME=${BUILD_TIME}

LABEL org.opencontainers.image.title="SolaraSphere Radio Atlas Backend" \
      org.opencontainers.image.source="https://github.com/solaranoir/radio-atlas" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.created="${BUILD_TIME}"

RUN groupadd --gid 10001 --system appuser \
    && useradd --uid 10001 --gid 10001 --system --home-dir /code --no-create-home appuser

# Use --chown directly on COPY to avoid duplicating layers with a separate chown -R RUN.
COPY --from=prod-venv --chown=appuser:appuser /opt/venv /opt/venv
COPY --chown=appuser:appuser alembic.ini /code/alembic.ini
COPY --chown=appuser:appuser migrations /code/migrations
COPY --chown=appuser:appuser app /code/app
COPY --chown=appuser:appuser --chmod=0755 scripts/start-api.sh /code/scripts/start-api.sh

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=3)"]

CMD ["/code/scripts/start-api.sh"]
