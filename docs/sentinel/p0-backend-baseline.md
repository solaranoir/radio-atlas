# Radio Atlas Backend P0 Baseline Report (`DISC-002-B` / #245)

- **Repository:** `solaranoir/radio-atlas`
- **Baseline Commit SHA:** `da1a72ad6750778c43be4b510d5c73703dc6a8b8` (`Merge pull request #290 from solaranoir/ph7story/7.2`)
- **Related Issues:** `#245` (`DISC-002-B`), `solaranoir/ionosphere-sentinel#2` (`DISC-002`)

## Environment & Dependencies

- **Python Version:** `Python 3.12.16` (`requires-python = ">=3.12"` in `backend/pyproject.toml`)
- **Runtime Dependencies:** `aiomqtt`, `fastapi`, `opentelemetry-api<1.46`, `uvicorn[standard]`, `httpx`, `pydantic`, `pydantic-settings`, `psycopg[binary]`, `alembic`, `anthropic>=1,<2`, `asyncpg`, `sqlalchemy==2.0.52`
- **Dev Dependencies:** `mypy`, `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`
- **Live Test Guard:** `live` marker is skipped unless `RADIO_ATLAS_LIVE_TESTS=1` (left unset for deterministic offline baseline).

## Commands Executed (Isolated Venv)

```bash
python3 -m venv /tmp/atlas-baseline-venv
/tmp/atlas-baseline-venv/bin/pip install -e "./backend[dev]"

# From backend/ with placeholder local DB URL (required at import time by app.main.create_app -> Settings):
RADIO_ATLAS_DATABASE_URL=postgresql+psycopg://radio_atlas:test_placeholder@localhost:5432/radio_atlas_test \
  /tmp/atlas-baseline-venv/bin/pytest tests/unit -m "not live" --tb=short

/tmp/atlas-baseline-venv/bin/ruff check .
/tmp/atlas-baseline-venv/bin/ruff format --check .
/tmp/atlas-baseline-venv/bin/mypy .
```

## Baseline Results

| Check | Result | Details |
| --- | --- | --- |
| Offline unit suite (`pytest tests/unit -m "not live"`) | **PASS** | `1402 passed` in `86.51s` (`0 failed`, `0 skipped`) |
| `ruff check .` | **PASS** | `All checks passed!` |
| `ruff format --check .` | **PASS** | `396 files already formatted` |
| `mypy .` (strict + `pydantic.mypy`) | **PASS** | `Success: no issues found in 355 source files` |
| Integration suite collection (`pytest tests/integration --collect-only`) | **155 tests collected** | Requires PostgreSQL 16 (executed automatically in GitHub Actions `.github/workflows/ci.yml` against `postgres:16`; no local PostgreSQL service is running in this isolated sandbox). |

### Notable Baseline Observations
1. `backend/app/main.py` calls `app = create_app()` at module import time, which validates `Settings()` and requires `RADIO_ATLAS_DATABASE_URL` to be set in the environment even for pure unit test runs.
2. `pytest-asyncio` emits a `PytestDeprecationWarning` because `asyncio_default_fixture_loop_scope` is unset in `backend/pyproject.toml` (recorded without altering baseline config).

## Representative API Responses (Sanitized, No Secrets)

Captured via FastAPI `TestClient(create_app())` with no live database or external calls:

```json
// GET /health -> 200 OK
{
  "status": "unknown",
  "providers": [
    {
      "provider": "noaa",
      "status": "unknown",
      "last_success_at": null,
      "last_failure_at": null,
      "last_error": null
    },
    {
      "provider": "psk_reporter",
      "status": "unknown",
      "last_success_at": null,
      "last_failure_at": null,
      "last_error": null
    }
  ]
}

// GET /health/noaa -> 200 OK
{
  "provider": "noaa",
  "status": "unknown",
  "last_success_at": null,
  "last_failure_at": null,
  "last_error": null
}

// GET /health/psk-reporter -> 200 OK
{
  "provider": "psk_reporter",
  "status": "unknown",
  "last_success_at": null,
  "last_failure_at": null,
  "last_error": null
}
```
