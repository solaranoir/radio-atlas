from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings


def connection_options(settings: Settings) -> str:
    """PostgreSQL settings applied to every connection this process opens.

    Parallel query workers are off: each is another backend process using
    memory, and they buy nothing on the production database's 0.1 CPU. The
    optional statement timeout stops one slow request from holding memory
    indefinitely. See docs/testing/Load_Test_Baselines.md (Story 8.3).
    """

    options = ["-c max_parallel_workers_per_gather=0"]
    timeout = settings.radio_atlas_db_statement_timeout_seconds
    if timeout:
        options.append(f"-c statement_timeout={timeout * 1000}")
    return " ".join(options)


@lru_cache
def get_engine() -> Engine:
    settings = Settings()

    return create_engine(
        settings.radio_atlas_database_url,
        connect_args={"options": connection_options(settings)},
    )


def create_session() -> Session:
    session_factory = sessionmaker(
        bind=get_engine(),
        class_=Session,
        autoflush=False,
        expire_on_commit=False,
    )

    return session_factory()
