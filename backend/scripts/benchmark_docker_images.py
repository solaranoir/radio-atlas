"""Benchmark Docker image sizes, layer counts, and cold vs cached build times (Story 4.2, #209).

Usage:
    cd backend
    python -m scripts.benchmark_docker_images --output benchmarks/results/docker-images.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]

SIZE_BUDGETS_MB: dict[str, float] = {
    "backend": 400.0,
    "frontend": 80.0,
}


def _docker_build(
    *,
    context: Path,
    dockerfile: Path,
    tag: str,
    target: str = "runtime",
    no_cache: bool = False,
) -> float:
    cmd = [
        "docker",
        "build",
        "--file",
        str(dockerfile),
        "--target",
        target,
        "--tag",
        tag,
    ]
    if no_cache:
        cmd.append("--no-cache")
    cmd.append(str(context))

    started = perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    elapsed = perf_counter() - started
    if proc.returncode != 0:
        raise RuntimeError(f"docker build failed for {tag}: {proc.stderr[-500:]}")
    return round(elapsed, 2)


def _inspect_image(tag: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["docker", "image", "inspect", tag],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(proc.stdout)[0]
    size_bytes = int(info["Size"])
    layers = info.get("RootFS", {}).get("Layers", [])
    return {
        "size_bytes": size_bytes,
        "size_mb": round(size_bytes / (1024 * 1024), 2),
        "layer_count": len(layers),
        "user": info.get("Config", {}).get("User", ""),
    }


def benchmark_images(*, measure_cold: bool = False) -> dict[str, Any]:
    targets = {
        "backend": (REPO_ROOT / "backend", REPO_ROOT / "backend" / "Dockerfile"),
        "frontend": (REPO_ROOT / "frontend", REPO_ROOT / "frontend" / "Dockerfile"),
    }
    report: dict[str, Any] = {"images": {}, "budgets_mb": SIZE_BUDGETS_MB}
    all_ok = True

    for name, (context, dockerfile) in targets.items():
        tag = f"radio-atlas-{name}:bench"
        cold_s = (
            _docker_build(context=context, dockerfile=dockerfile, tag=tag, no_cache=True)
            if measure_cold
            else None
        )
        warm_s = _docker_build(context=context, dockerfile=dockerfile, tag=tag, no_cache=False)
        meta = _inspect_image(tag)
        within_budget = meta["size_mb"] <= SIZE_BUDGETS_MB[name]
        all_ok = all_ok and within_budget
        report["images"][name] = {
            **meta,
            "cold_build_seconds": cold_s,
            "warm_build_seconds": warm_s,
            "budget_mb": SIZE_BUDGETS_MB[name],
            "within_budget": within_budget,
        }

    report["passed"] = all_ok
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark Radio Atlas production Docker images.")
    parser.add_argument("--measure-cold", action="store_true", help="Also time --no-cache build.")
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    result = benchmark_images(measure_cold=args.measure_cold)
    rendered = json.dumps(result, indent=2) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
