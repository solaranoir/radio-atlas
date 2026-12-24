"""Database engine, tuned connection pooling, cached sessionmaker, and slow-query logging."""

from __future__ import annotations

from functools import lru_cache
from time import perf_counter
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.logging.logger import get_logger
from app.performance.profiler import normalize_sql

logger = get_logger(__name__)

_SLOW_QUERY_SQL_PREVIEW_CHARS = 300


def connection_options(settings: Settings) -> str:
    """PostgreSQL settings applied to every connection this process opens.

    Parallel query workers are off: each is another backend process using
    memory, and they buy nothing on the production database's 0.1 CPU. The
    optional statement timeout stops one slow request from holding memory
    indefinitely. See docs/testing/Load_Test_Baselines.md (Story 8.3).
    """

    options = ["-c max_parallel_workers_per_gather=0"]
    timeout = settings.radio_atlas_db_statement_timeout_seconds
    if timeout:
        options.append(f"-c statement_timeout={timeout * 1000}")
    return " ".join(options)


def attach_slow_query_logger(engine: Engine, *, threshold_ms: int) -> None:
    """Emit structured warnings when a SQL statement exceeds ``threshold_ms``.

    Never logs bound parameter values so sensitive fields cannot leak.
    """

    if threshold_ms <= 0:
        return

    def _before_execute(
        conn: Any,
        _cursor: Any,
        _statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        conn.info.setdefault("_query_start_times", []).append(perf_counter())

    def _after_execute(
        conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        starts: list[float] = conn.info.get("_query_start_times", [])
        if not starts:
            return
        duration_ms = round((perf_counter() - starts.pop()) * 1000.0, 2)
        if duration_ms >= threshold_ms:
            logger.warning(
                "Slow database query detected",
                extra={
                    "event": "slow_query",
                    "operation": "database",
                    "duration_ms": duration_ms,
                    "threshold_ms": threshold_ms,
                    "sql_preview": normalize_sql(statement)[:_SLOW_QUERY_SQL_PREVIEW_CHARS],
                },
            )

    event.listen(engine, "before_cursor_execute", _before_execute)
    event.listen(engine, "after_cursor_execute", _after_execute)


def build_engine(settings: Settings) -> Engine:
    """Construct a pooled SQLAlchemy engine honoring Render-safe limits."""

    engine = create_engine(
        settings.radio_atlas_database_url,
        connect_args={"options": connection_options(settings)},
        pool_size=settings.radio_atlas_db_pool_size,
        max_overflow=settings.radio_atlas_db_max_overflow,
        pool_timeout=settings.radio_atlas_db_pool_timeout_seconds,
        pool_recycle=settings.radio_atlas_db_pool_recycle_seconds,
        pool_pre_ping=settings.radio_atlas_db_pool_pre_ping,
    )
    attach_slow_query_logger(engine, threshold_ms=settings.radio_atlas_db_slow_query_ms)
    return engine


@lru_cache
def get_engine() -> Engine:
    settings = Settings()
    return build_engine(settings)


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    """Return a single cached sessionmaker bound to the process engine."""

    return sessionmaker(
        bind=get_engine(),
        class_=Session,
        autoflush=False,
        expire_on_commit=False,
    )


def create_session() -> Session:
    return get_session_factory()()
