"""Guards render.yaml's worker buildFilter, which skips deploys for app/ai changes."""

import subprocess
import sys


def test_the_worker_does_not_import_the_ai_package() -> None:
    script = (
        "import sys\n"
        "import app.ingestion.worker\n"
        "loaded = sorted(name for name in sys.modules if name == 'app.ai' "
        "or name.startswith('app.ai.'))\n"
        "print(','.join(loaded))\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == "", (
        "The worker imports app.ai; remove backend/app/ai/** from the worker's "
        "ignoredPaths in render.yaml, or the worker will run stale code."
    )
