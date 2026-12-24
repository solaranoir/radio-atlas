from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
from time import perf_counter
from typing import Any

import httpx

from app.logging.logger import get_logger

logger = get_logger(__name__)

RETRYABLE_STATUS_CODES = {
    429,
    500,
    502,
    503,
    504,
}

DEFAULT_HTTP_LIMITS = httpx.Limits(
    max_keepalive_connections=10,
    max_connections=20,
)


@dataclass(frozen=True)
class _ConditionalCacheEntry:
    etag: str | None
    last_modified: str | None
    payload: Any


def _cache_key(
    url: str,
    params: dict[str, Any] | None,
) -> tuple[str, tuple[tuple[str, str], ...]]:
    if not params:
        return (url, ())
    return (url, tuple(sorted((str(key), str(value)) for key, value in params.items())))


class HttpClientError(RuntimeError):
    """Base exception raised by the application HTTP client."""


class HttpResponseError(HttpClientError):
    """Raised when a server returns an unsuccessful HTTP response."""


class HttpJsonDecodeError(HttpClientError):
    """Raised when an HTTP response does not contain valid JSON."""


class JsonHttpClient:
    """Reusable asynchronous HTTP client for JSON APIs."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
        max_attempts: int = 3,
        backoff_seconds: float = 0.5,
        conditional_cache: bool = False,
        max_cache_entries: int = 64,
    ) -> None:
        self._client = client or httpx.AsyncClient(limits=DEFAULT_HTTP_LIMITS)
        self._owns_client = client is None
        self._timeout_seconds = timeout_seconds
        self._max_attempts = max_attempts
        self._backoff_seconds = backoff_seconds
        self._conditional_cache = conditional_cache
        self._max_cache_entries = max(1, max_cache_entries)
        self._cache: OrderedDict[
            tuple[str, tuple[tuple[str, str], ...]],
            _ConditionalCacheEntry,
        ] = OrderedDict()

    @property
    def cache_size(self) -> int:
        return len(self._cache)

    def clear_cache(self) -> None:
        self._cache.clear()

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        key = _cache_key(url, params) if self._conditional_cache else None
        cached_entry = self._cache.get(key) if key is not None else None
        request_headers: dict[str, str] | None = None
        if cached_entry is not None:
            headers: dict[str, str] = {}
            if cached_entry.etag:
                headers["If-None-Match"] = cached_entry.etag
            if cached_entry.last_modified:
                headers["If-Modified-Since"] = cached_entry.last_modified
            if headers:
                request_headers = headers

        for attempt in range(1, self._max_attempts + 1):
            started_at = perf_counter()

            try:
                response = await self._client.get(
                    url,
                    params=params,
                    headers=request_headers,
                    timeout=self._timeout_seconds,
                )

                duration_ms = round(
                    (perf_counter() - started_at) * 1000,
                    2,
                )

                if response.status_code == 304 and cached_entry is not None and key is not None:
                    self._cache.move_to_end(key)
                    logger.info(
                        "HTTP request completed",
                        extra={
                            "operation": "http_get",
                            "url": url,
                            "status_code": response.status_code,
                            "duration_ms": duration_ms,
                            "attempt": attempt,
                            "cache_hit": True,
                        },
                    )
                    return cached_entry.payload

                logger.info(
                    "HTTP request completed",
                    extra={
                        "operation": "http_get",
                        "url": url,
                        "status_code": response.status_code,
                        "duration_ms": duration_ms,
                        "attempt": attempt,
                    },
                )

                if response.status_code in RETRYABLE_STATUS_CODES:
                    raise httpx.HTTPStatusError(
                        "Retryable HTTP response",
                        request=response.request,
                        response=response,
                    )

                response.raise_for_status()

                try:
                    payload = response.json()
                except ValueError as exc:
                    logger.warning(
                        "HTTP response contained invalid JSON",
                        extra={
                            "operation": "http_get",
                            "url": url,
                            "attempt": attempt,
                            "max_attempts": self._max_attempts,
                        },
                    )

                    if attempt == self._max_attempts:
                        raise HttpJsonDecodeError(
                            f"Response from {url} was not valid JSON"
                        ) from exc
                else:
                    if key is not None:
                        etag = response.headers.get("etag")
                        last_modified = response.headers.get("last-modified")
                        if etag or last_modified:
                            self._cache[key] = _ConditionalCacheEntry(
                                etag=etag,
                                last_modified=last_modified,
                                payload=payload,
                            )
                            self._cache.move_to_end(key)
                            while len(self._cache) > self._max_cache_entries:
                                self._cache.popitem(last=False)
                    return payload
            except httpx.TimeoutException as exc:
                logger.warning(
                    "HTTP request timed out",
                    extra={
                        "operation": "http_get",
                        "url": url,
                        "attempt": attempt,
                        "max_attempts": self._max_attempts,
                    },
                )

                if attempt == self._max_attempts:
                    raise HttpClientError(
                        f"Request to {url} timed out after {self._max_attempts} attempts"
                    ) from exc

            except httpx.TransportError as exc:
                logger.warning(
                    "HTTP transport error",
                    extra={
                        "operation": "http_get",
                        "url": url,
                        "attempt": attempt,
                        "max_attempts": self._max_attempts,
                        "error": str(exc),
                    },
                )

                if attempt == self._max_attempts:
                    raise HttpClientError(
                        f"Request to {url} failed after {self._max_attempts} attempts"
                    ) from exc

            except httpx.HTTPStatusError as exc:
                status_code = exc.response.status_code

                retryable = status_code in RETRYABLE_STATUS_CODES

                logger.warning(
                    "HTTP response error",
                    extra={
                        "operation": "http_get",
                        "url": url,
                        "status_code": status_code,
                        "attempt": attempt,
                        "max_attempts": self._max_attempts,
                        "retryable": retryable,
                    },
                )

                if not retryable or attempt == self._max_attempts:
                    raise HttpResponseError(
                        f"Request to {url} returned HTTP {status_code}"
                    ) from exc
            delay = self._backoff_seconds * (2 ** (attempt - 1))

            logger.info(
                "Retrying HTTP request",
                extra={
                    "operation": "http_retry",
                    "url": url,
                    "attempt": attempt,
                    "next_attempt": attempt + 1,
                    "delay_seconds": delay,
                },
            )

            await asyncio.sleep(delay)

        raise HttpClientError(f"Request to {url} failed unexpectedly")

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def __aenter__(self) -> JsonHttpClient:
        return self

    async def __aexit__(
        self,
        exc_type: object,
        exc: BaseException | None,
        traceback: object,
    ) -> None:
        await self.aclose()
