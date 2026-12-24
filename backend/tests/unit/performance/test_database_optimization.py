"""Unit tests for Story 5.2 database pool tuning, slow-query logging, and index cleanup."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.pool import QueuePool

from app.config import Settings
from app.infrastructure.database.base import Base
from app.infrastructure.database.session import (
    attach_slow_query_logger,
    build_engine,
    create_session,
    get_session_factory,
)
from app.performance.profiler import audit_redundant_indexes

REPO_ROOT = Path(__file__).resolve().parents[4]


def test_orm_metadata_has_zero_redundant_leftmost_prefix_indexes() -> None:
    import app.infrastructure.database.models  # noqa: F401

    assert audit_redundant_indexes(Base.metadata) == []


def test_build_engine_applies_render_safe_pool_configuration() -> None:
    settings = Settings(
        radio_atlas_database_url="postgresql+psycopg://radio_atlas:test@localhost:5432/test",
        radio_atlas_db_pool_size=4,
        radio_atlas_db_max_overflow=2,
        radio_atlas_db_pool_timeout_seconds=15,
        radio_atlas_db_pool_recycle_seconds=900,
        radio_atlas_db_pool_pre_ping=True,
        radio_atlas_db_slow_query_ms=250,
    )
    engine = build_engine(settings)
    try:
        pool = engine.pool
        assert isinstance(pool, QueuePool)
        assert pool.size() == 4
        assert pool._max_overflow == 2  # noqa: SLF001
        assert pool._timeout == 15  # noqa: SLF001
        assert pool._recycle == 900  # noqa: SLF001
        assert pool._pre_ping is True  # noqa: SLF001
    finally:
        engine.dispose()


def test_session_factory_is_cached_across_create_session_calls() -> None:
    first_factory = get_session_factory()
    second_factory = get_session_factory()
    assert first_factory is second_factory

    session = create_session()
    try:
        assert session.bind is first_factory.kw["bind"]
    finally:
        session.close()


def test_slow_query_logger_emits_structured_warning_without_bound_values(
    caplog: pytest.LogCaptureFixture,
) -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    attach_slow_query_logger(engine, threshold_ms=1)

    # Set threshold to 0? 0 disables; force a >=1ms query via sleep-like recursive CTE.
    with caplog.at_level(logging.WARNING), engine.connect() as conn:
        conn.execute(
            text(
                "WITH RECURSIVE cnt(x) AS "
                "(SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 20000) "
                "SELECT count(*), :secret_param FROM cnt"
            ),
            {"secret_param": "super-secret-value-999"},
        ).fetchall()

    slow_records = [r for r in caplog.records if getattr(r, "event", None) == "slow_query"]
    assert slow_records
    record = slow_records[0]
    assert getattr(record, "operation", None) == "database"
    assert getattr(record, "duration_ms", 0.0) >= 1.0
    sql_preview = str(getattr(record, "sql_preview", ""))
    assert "WITH RECURSIVE" in sql_preview
    assert "super-secret-value-999" not in sql_preview


def test_render_yaml_caps_combined_database_connections() -> None:
    render_cfg = (REPO_ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "RADIO_ATLAS_DB_POOL_SIZE" in render_cfg
    assert "RADIO_ATLAS_DB_MAX_OVERFLOW" in render_cfg


def test_index_cleanup_migration_links_cleanly_to_previous_head() -> None:
    migration_path = (
        REPO_ROOT / "backend/migrations/versions/e7f1b4c2a8d9_drop_redundant_prefix_indexes.py"
    )
    content = migration_path.read_text(encoding="utf-8")
    assert 'revision: str = "e7f1b4c2a8d9"' in content
    assert 'down_revision: str | Sequence[str] | None = "c4e8a2f1d9b3"' in content
    assert "ix_analytics_station_hourly_bucket_start" in content
    assert "def downgrade() -> None:" in content
