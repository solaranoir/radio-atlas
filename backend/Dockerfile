# Production multi-stage Dockerfile for SolaraSphere: Radio Atlas backend
# Default final target: `runtime` (minimal, non-root, production dependencies only).
# Test/loadtest compose files use `--target dev`.

FROM python:3.12.16-slim-bookworm AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /code


FROM base AS builder

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml /code/pyproject.toml
COPY app /code/app

RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir .


FROM builder AS dev

RUN python -m pip install --no-cache-dir -e ".[dev]"

COPY alembic.ini /code/alembic.ini
COPY migrations /code/migrations
COPY scripts /code/scripts
COPY tests /code/tests
RUN chmod +x /code/scripts/*.sh

EXPOSE 8000
CMD ["/code/scripts/start-api.sh"]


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

COPY --from=builder /opt/venv /opt/venv
COPY alembic.ini /code/alembic.ini
COPY migrations /code/migrations
COPY app /code/app
COPY scripts/start-api.sh /code/scripts/start-api.sh

RUN chmod +x /code/scripts/start-api.sh \
    && chown -R appuser:appuser /code

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=3)"]

CMD ["/code/scripts/start-api.sh"]
