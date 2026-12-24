# Radio Atlas P1 Sentinel Development Pin Verification (`SEN-005-C` / #250)

- **Repository:** `solaranoir/radio-atlas`
- **Pinned Dependency:** `ionosphere-sentinel` `v0.2.0a1` (prerelease: `https://github.com/solaranoir/ionosphere-sentinel/releases/tag/v0.2.0a1`)
- **Immutable Reference:**
  `ionosphere-sentinel @ https://github.com/solaranoir/ionosphere-sentinel/archive/9cfd4835dd81a3c74fa14190455ed8ecae51c4ca.tar.gz#sha256=8269ac4987969db612d60e0525127e3754e689245f9776700310a6138be44147`
- **Configuration Scope:** `[project.optional-dependencies].sentinel-dev` in `backend/pyproject.toml` (with `[tool.hatch.metadata] allow-direct-references = true`).
- **Production Isolation:** Kept strictly outside `[project].dependencies` and `[project.optional-dependencies].dev` (which `backend/Dockerfile` installs), so production Docker builds, runtime dependencies, and runtime behavior are 100% unchanged until P2.

## Verification Results (Clean Python 3.12.16 Venv)

```bash
python3 -m venv /tmp/atlas-sentinel-pin-venv
/tmp/atlas-sentinel-pin-venv/bin/pip install -e "./backend[dev,sentinel-dev]"
```

- **Install & SHA-256 verification:** Passed (no `git` binary required).
- **Import smoke check:** `sentinel.__version__ == "0.2.0a1"`, `42` public exports (`InstrumentHealth`, `PipelineStage`, `Availability`, `Freshness`, `apply_heartbeat_expiry`) imported cleanly alongside `app.main.create_app()`.
- **Runtime dependency audit:** Verified `ionosphere-sentinel` is absent from core `solarasphere-radio-atlas-backend` runtime requirements.
- **Static & unit checks:** `ruff check .` passed, `ruff format --check .` (396 files) passed, strict `mypy .` (355 files) passed, and `pytest tests/unit/ingestion tests/unit/test_health.py tests/unit/test_deployment_config.py tests/unit/api/test_health.py` passed (`106 passed in 11.98s`).
- **Full regression suite:** Verified via `Backend CI` on this PR (`alembic upgrade head`, all unit + 155 PostgreSQL 16 integration tests, and `pip install .`).
