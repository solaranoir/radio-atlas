"""Backend profiling utilities: latency stats, SQLAlchemy query profiler, and index audit.

Phase 5 Story 5.1 (#214). Provides lightweight, zero-dependency instrumentation
to measure API, job, and SQL query performance and detect redundant B-tree
indexes on SQLAlchemy metadata.
"""

from __future__ import annotations

import cProfile
import math
import pstats
import re
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from sqlalchemy import Engine, MetaData, UniqueConstraint, event

_WHITESPACE_RE = re.compile(r"\s+")


def normalize_sql(statement: str) -> str:
    """Collapse whitespace so repeated SQL templates group cleanly in profiles."""

    return _WHITESPACE_RE.sub(" ", statement.strip())


def percentile(values: Sequence[float], fraction: float) -> float:
    """Nearest-rank percentile for a non-empty sequence."""

    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(math.ceil(fraction * len(ordered)), 1)
    return float(ordered[min(rank - 1, len(ordered) - 1)])


@dataclass(frozen=True)
class LatencySummary:
    """Summary statistics in milliseconds for a latency sample series."""

    count: int
    min_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    mean_ms: float

    def as_dict(self) -> dict[str, float | int]:
        return {
            "count": self.count,
            "min_ms": self.min_ms,
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "p99_ms": self.p99_ms,
            "max_ms": self.max_ms,
            "mean_ms": self.mean_ms,
        }


def summarize_latencies(samples_ms: Sequence[float]) -> LatencySummary:
    """Compute min/p50/p95/p99/max/mean milliseconds from raw latency samples."""

    if not samples_ms:
        return LatencySummary(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    ordered = sorted(float(v) for v in samples_ms)
    return LatencySummary(
        count=len(ordered),
        min_ms=round(ordered[0], 3),
        p50_ms=round(percentile(ordered, 0.50), 3),
        p95_ms=round(percentile(ordered, 0.95), 3),
        p99_ms=round(percentile(ordered, 0.99), 3),
        max_ms=round(ordered[-1], 3),
        mean_ms=round(sum(ordered) / len(ordered), 3),
    )


def benchmark_callable(fn: Callable[[], Any], *, iterations: int = 100) -> LatencySummary:
    """Time a synchronous callable over ``iterations`` runs."""

    samples: list[float] = []
    for _ in range(iterations):
        started = perf_counter()
        fn()
        samples.append((perf_counter() - started) * 1000.0)
    return summarize_latencies(samples)


@dataclass(frozen=True)
class CpuHotspot:
    function: str
    calls: int
    total_ms: float
    cumulative_ms: float


def profile_cpu(fn: Callable[[], Any], *, top_n: int = 10) -> list[CpuHotspot]:
    """Run ``cProfile`` on ``fn`` and return the top ``top_n`` cumulative hotspots."""

    profiler = cProfile.Profile()
    profiler.enable()
    try:
        fn()
    finally:
        profiler.disable()

    stats = pstats.Stats(profiler)
    rows: list[CpuHotspot] = []
    for (filename, lineno, funcname), (_cc, nc, tt, ct, _callers) in stats.stats.items():  # type: ignore[attr-defined]
        rows.append(
            CpuHotspot(
                function=f"{filename}:{lineno}:{funcname}",
                calls=int(nc),
                total_ms=round(float(tt) * 1000.0, 3),
                cumulative_ms=round(float(ct) * 1000.0, 3),
            )
        )
    rows.sort(key=lambda item: item.cumulative_ms, reverse=True)
    return rows[:top_n]


@dataclass(frozen=True)
class SqlQueryEvent:
    statement: str
    duration_ms: float


@dataclass(frozen=True)
class SqlQueryReport:
    query_count: int
    total_ms: float
    latency: LatencySummary
    slow_queries: list[SqlQueryEvent]
    repeated_statements: dict[str, int]


class QueryProfiler:
    """SQLAlchemy engine event profiler capturing query durations and N+1 repeats."""

    def __init__(self, *, slow_threshold_ms: float = 100.0) -> None:
        self.slow_threshold_ms = slow_threshold_ms
        self.events: list[SqlQueryEvent] = []
        self._starts: list[float] = []

    def _before(
        self,
        _conn: Any,
        _cursor: Any,
        _statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        self._starts.append(perf_counter())

    def _after(
        self,
        _conn: Any,
        _cursor: Any,
        statement: str,
        _parameters: Any,
        _context: Any,
        _executemany: bool,
    ) -> None:
        started = self._starts.pop() if self._starts else perf_counter()
        duration_ms = round((perf_counter() - started) * 1000.0, 3)
        self.events.append(
            SqlQueryEvent(statement=normalize_sql(statement), duration_ms=duration_ms)
        )

    @contextmanager
    def attach(self, engine: Engine) -> Iterator[QueryProfiler]:
        """Attach listeners to ``engine`` for the duration of the context block."""

        event.listen(engine, "before_cursor_execute", self._before)
        event.listen(engine, "after_cursor_execute", self._after)
        try:
            yield self
        finally:
            event.remove(engine, "before_cursor_execute", self._before)
            event.remove(engine, "after_cursor_execute", self._after)

    def report(self) -> SqlQueryReport:
        durations = [ev.duration_ms for ev in self.events]
        counts = Counter(ev.statement for ev in self.events)
        repeated = {stmt: cnt for stmt, cnt in counts.items() if cnt > 1}
        slow = [ev for ev in self.events if ev.duration_ms >= self.slow_threshold_ms]
        return SqlQueryReport(
            query_count=len(self.events),
            total_ms=round(sum(durations), 3),
            latency=summarize_latencies(durations),
            slow_queries=slow,
            repeated_statements=repeated,
        )


@dataclass(frozen=True)
class RedundantIndexFinding:
    """A non-unique B-tree index covered by the leftmost prefix of a wider index/constraint."""

    table: str
    redundant_index: str
    redundant_columns: tuple[str, ...]
    covered_by: str
    covering_columns: tuple[str, ...]


def audit_redundant_indexes(metadata: MetaData) -> list[RedundantIndexFinding]:
    """Identify non-unique indexes whose column list is a strict prefix of a wider index."""

    findings: list[RedundantIndexFinding] = []
    for table in sorted(metadata.tables.values(), key=lambda t: t.name):
        # Collect all candidate B-tree column tuples (unique constraints + indexes).
        all_specs: list[tuple[str, tuple[str, ...], bool, bool]] = []
        for constraint in table.constraints:
            if isinstance(constraint, UniqueConstraint):
                cols = tuple(col.name for col in constraint.columns)
                if cols:
                    all_specs.append((str(constraint.name or "unique"), cols, True, False))
        for index in table.indexes:
            cols = tuple(col.name for col in index.columns)
            pg_options = (
                dict(index.dialect_options["postgresql"])
                if "postgresql" in index.dialect_options
                else {}
            )
            is_partial = pg_options.get("where") is not None
            if cols:
                all_specs.append((str(index.name), cols, bool(index.unique), is_partial))

        for name, cols, is_unique, is_partial in all_specs:
            if is_unique or is_partial:
                continue
            for other_name, other_cols, _other_unique, other_partial in all_specs:
                if other_name == name or other_partial:
                    continue
                if len(other_cols) > len(cols) and other_cols[: len(cols)] == cols:
                    findings.append(
                        RedundantIndexFinding(
                            table=table.name,
                            redundant_index=name,
                            redundant_columns=cols,
                            covered_by=other_name,
                            covering_columns=other_cols,
                        )
                    )
                    break

    return findings
