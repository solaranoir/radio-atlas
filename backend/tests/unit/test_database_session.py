import pytest

from app.config import Settings
from app.infrastructure.database.session import connection_options


def _settings(monkeypatch: pytest.MonkeyPatch, timeout: str | None) -> Settings:
    monkeypatch.setenv("RADIO_ATLAS_DATABASE_URL", "postgresql://u:p@localhost/db")
    if timeout is None:
        monkeypatch.delenv("RADIO_ATLAS_DB_STATEMENT_TIMEOUT_SECONDS", raising=False)
    else:
        monkeypatch.setenv("RADIO_ATLAS_DB_STATEMENT_TIMEOUT_SECONDS", timeout)
    return Settings()


def test_parallel_workers_are_always_off_and_timeout_defaults_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    options = connection_options(_settings(monkeypatch, None))

    assert options == "-c max_parallel_workers_per_gather=0"


def test_statement_timeout_is_set_in_milliseconds(monkeypatch: pytest.MonkeyPatch) -> None:
    options = connection_options(_settings(monkeypatch, "30"))

    assert options == "-c max_parallel_workers_per_gather=0 -c statement_timeout=30000"


def test_negative_statement_timeout_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError):
        _settings(monkeypatch, "-1")
