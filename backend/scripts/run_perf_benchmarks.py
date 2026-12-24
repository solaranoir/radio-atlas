"""CLI runner for Phase 5 Story 5.5 backend performance benchmarks (#218).

Usage:
    cd backend
    RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test@localhost:5432/test \\
      python -m scripts.run_perf_benchmarks --output benchmarks/results/phase5-performance.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from app.performance.benchmarks import run_all_benchmarks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Phase 5 backend performance benchmarks.")
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional JSON file path to persist benchmark results.",
    )
    args = parser.parse_args(argv)
    results = asyncio.run(run_all_benchmarks())
    rendered = json.dumps(results, indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    sys.exit(main())
