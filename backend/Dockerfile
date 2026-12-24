FROM python:3.12-slim

ARG BUILD_VERSION=0.1.0
ARG GIT_SHA=dev
ARG BUILD_TIME=unknown

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV RADIO_ATLAS_BUILD_VERSION=${BUILD_VERSION}
ENV RADIO_ATLAS_GIT_SHA=${GIT_SHA}
ENV RADIO_ATLAS_BUILD_TIME=${BUILD_TIME}

WORKDIR /code


COPY pyproject.toml /code/pyproject.toml
COPY alembic.ini /code/alembic.ini
COPY migrations /code/migrations
COPY app /code/app
COPY tests /code/tests
COPY scripts /code/scripts

RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir -e ".[dev]" \
    && chmod +x /code/scripts/*.sh

EXPOSE 8000

CMD ["/code/scripts/start-api.sh"]
