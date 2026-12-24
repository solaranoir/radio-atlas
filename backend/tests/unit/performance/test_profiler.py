"""Unit tests for Story 5.1 backend performance profiling utilities."""

from __future__ import annotations

from sqlalchemy import (
    Column,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    create_engine,
    text,
)

from app.infrastructure.database.base import Base
from app.performance.profiler import (
    QueryProfiler,
    audit_redundant_indexes,
    benchmark_callable,
    normalize_sql,
    profile_cpu,
    summarize_latencies,
)


def test_summarize_latencies_computes_percentiles() -> None:
    summary = summarize_latencies([10.0, 20.0, 30.0, 40.0, 100.0])
    assert summary.count == 5
    assert summary.min_ms == 10.0
    assert summary.p50_ms == 30.0
    assert summary.p95_ms == 100.0
    assert summary.max_ms == 100.0
    assert summary.mean_ms == 40.0
    assert summarize_latencies([]).count == 0


def test_benchmark_callable_and_cpu_profiler() -> None:
    result = benchmark_callable(lambda: sum(range(100)), iterations=15)
    assert result.count == 15
    assert result.min_ms >= 0.0
    assert result.max_ms >= result.min_ms

    hotspots = profile_cpu(lambda: sum(i * i for i in range(500)), top_n=5)
    assert hotspots
    assert hotspots[0].cumulative_ms >= 0.0


def test_query_profiler_captures_counts_slow_queries_and_repeats() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    profiler = QueryProfiler(slow_threshold_ms=0.0)
    with profiler.attach(engine), engine.connect() as conn:
        conn.execute(text("SELECT 1"))
        conn.execute(text("SELECT   1"))
        conn.execute(text("SELECT 2"))

    report = profiler.report()
    assert report.query_count == 3
    assert report.total_ms >= 0.0
    assert report.repeated_statements == {"SELECT 1": 2}
    assert len(report.slow_queries) == 3
    assert normalize_sql("SELECT\n  1\tFROM  dual") == "SELECT 1 FROM dual"


def test_audit_redundant_indexes_identifies_leftmost_prefix_duplicates() -> None:
    metadata = MetaData()
    Table(
        "demo_metrics",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("bucket_start", String),
        Column("band", String),
        UniqueConstraint("bucket_start", "band", name="uq_demo_bucket_band"),
        Index("ix_demo_bucket_start", "bucket_start"),
        Index("ix_demo_band", "band"),
    )

    findings = audit_redundant_indexes(metadata)
    assert len(findings) == 1
    assert findings[0].redundant_index == "ix_demo_bucket_start"
    assert findings[0].covered_by == "uq_demo_bucket_band"

    # Also verifies our ORM models audit runs cleanly against Base.metadata.
    import app.infrastructure.database.models  # noqa: F401

    orm_findings = audit_redundant_indexes(Base.metadata)
    assert isinstance(orm_findings, list)
