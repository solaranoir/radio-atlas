"""Backend performance profiling, query auditing, and caching primitives (Phase 5 Epic 5).

Modules in this package must never import ``app.ai`` so the ingestion worker can
use them without breaking ``tests/unit/ingestion/test_worker_imports.py``.
"""
