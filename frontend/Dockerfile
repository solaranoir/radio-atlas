# syntax=docker/dockerfile:1.7
# Production multi-stage Dockerfile for SolaraSphere: Radio Atlas frontend
# Compiles Vite/React assets with pinned Node 24 + BuildKit npm cache and serves via unprivileged Nginx.

FROM node:24.14.0-alpine3.22 AS builder

WORKDIR /app

COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --prefer-offline --no-audit --no-fund

COPY index.html perf-budgets.json tsconfig.json tsconfig.app.json tsconfig.node.json vite.config.ts ./
COPY public ./public
COPY src ./src

ARG VITE_API_BASE_URL=""
ARG VITE_OBSERVABILITY_RUM_ENABLED="false"
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_OBSERVABILITY_RUM_ENABLED=${VITE_OBSERVABILITY_RUM_ENABLED}

RUN npm run build


FROM nginxinc/nginx-unprivileged:1.27.5-alpine3.21 AS runtime

ARG BUILD_VERSION=0.1.0
ARG GIT_SHA=dev
ARG BUILD_TIME=unknown

LABEL org.opencontainers.image.title="SolaraSphere Radio Atlas Frontend" \
      org.opencontainers.image.source="https://github.com/solaranoir/radio-atlas" \
      org.opencontainers.image.version="${BUILD_VERSION}" \
      org.opencontainers.image.revision="${GIT_SHA}" \
      org.opencontainers.image.created="${BUILD_TIME}"

USER 0
RUN apk upgrade --no-cache
USER 101

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD ["wget", "-qO-", "http://127.0.0.1:8080/nginx-health"]
