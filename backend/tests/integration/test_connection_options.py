import pytest
from psycopg.errors import QueryCanceled
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from app.config import Settings
from app.infrastructure.database.session import connection_options


def test_connections_apply_options_and_cancel_slow_statements(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RADIO_ATLAS_DB_STATEMENT_TIMEOUT_SECONDS", "1")
    settings = Settings()
    engine = create_engine(
        settings.radio_atlas_database_url,
        connect_args={"options": connection_options(settings)},
    )
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SHOW max_parallel_workers_per_gather")) == "0"
            assert connection.scalar(text("SHOW statement_timeout")) == "1s"

            with pytest.raises(OperationalError) as caught:
                connection.execute(text("SELECT pg_sleep(3)"))

        assert isinstance(caught.value.orig, QueryCanceled)
    finally:
        engine.dispose()
