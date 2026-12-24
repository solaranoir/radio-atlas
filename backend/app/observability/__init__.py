"""Production observability primitives (Phase 5 Epic 2, ADR-012).

Modules in this package must never import ``app.ai`` so the ingestion worker can
use them without breaking ``tests/unit/ingestion/test_worker_imports.py``.
"""
