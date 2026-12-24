from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[2]

# Retention keeps at least yesterday in full. The daily incremental refresh
# skips days retention has already rolled up, so a shorter window is safe.
MIN_SPOT_RETENTION_DAYS = 1


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ROOT_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    radio_atlas_cors_origins: list[str] = ["http://localhost:5173"]
    radio_atlas_ingestion_enabled: bool = True
    radio_atlas_aggregation_enabled: bool = False
    # Refresh anomaly baselines after each daily rollup run (Story 5.2).
    radio_atlas_baselines_enabled: bool = False
    # Score and store anomalies after hourly/daily rollups (Story 5.3). Needs
    # stored baselines, so enable together with RADIO_ATLAS_BASELINES_ENABLED.
    radio_atlas_anomalies_enabled: bool = False
    # Count hourly rollups in the worker as spots are stored, so recent hours
    # need no raw-spot rollup (issue #110). Off: every hour is rolled up from
    # raw spots, as before.
    radio_atlas_live_rollups_enabled: bool = True
    # Build daily rollups from 24 completed hourly rollup buckets instead of
    # rescanning raw spots (issue #128, Story 5.4). Falls back to raw spots
    # whenever fewer than 24 hourly buckets exist for the day.
    radio_atlas_daily_from_hourly_enabled: bool = False
    # Sentinel pipeline health collection (P2, ATLAS-101..103). Off by default
    # until staging verification completes.
    radio_atlas_sentinel_collection_enabled: bool = False
    radio_atlas_sentinel_event_retention_days: int = Field(default=30, ge=1)
    # Model provider for AI features (Phase 4). "mock" costs nothing and is
    # the default everywhere; real providers are opt-in (ADR-011).
    radio_atlas_ai_provider: Literal["mock", "anthropic"] = "mock"
    # Used by the anthropic provider (ADR-011). Claude Haiku 5.5 always
    # thinks; thinking is billed as output, so effort defaults to low. The API
    # key is read from ANTHROPIC_API_KEY.
    radio_atlas_ai_model: str = "claude-haiku-5-5"
    radio_atlas_ai_effort: Literal["low", "medium", "high"] = "low"
    radio_atlas_ai_timeout_seconds: float = Field(default=60.0, gt=0)
    # Story 2.3 limits. The budget is the hard cap on spend per UTC day.
    radio_atlas_ai_daily_budget_usd: Decimal = Field(default=Decimal("2.00"), ge=0)
    radio_atlas_ai_visitor_calls_per_hour: int = Field(default=10, gt=0)
    radio_atlas_ai_regenerations_per_day: int = Field(default=3, ge=0)
    # Story 3.2: override the prompt template version per purpose, for
    # example "qso_story=qso_story@2". Empty: app/ai/prompts/selection.toml.
    radio_atlas_ai_prompts: str = ""
    # Story 4.4: the QSO Story API. Off until the provider and budget are
    # ready for visitors. Visitors are identified by a salted hash of their
    # IP address, never stored raw; without a salt, story requests are refused.
    radio_atlas_qso_stories_enabled: bool = False
    radio_atlas_visitor_hash_salt: SecretStr | None = Field(default=None, min_length=16)
    # Proxies in front of the API that append to X-Forwarded-For (Render: 1).
    radio_atlas_trusted_proxy_hops: int = Field(default=1, ge=0)
    # Phase 4 Epic 5: the forecast model used when a request names none
    # (docs/architecture/Forecast_Engine.md).
    radio_atlas_forecast_model: Literal["seasonal_baseline", "persistence"] = "seasonal_baseline"

    @field_validator("radio_atlas_database_url", mode="before")
    @classmethod
    def use_psycopg_driver(cls, value: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    radio_atlas_env: str = "development"
    radio_atlas_log_level: str = "INFO"
    radio_atlas_service_name: str = ""
    # Phase 5 Story 3.2 build artifact metadata (populated by Docker build args / Render env).
    radio_atlas_build_version: str = ""
    radio_atlas_git_sha: str = ""
    radio_atlas_build_time: str = ""
    radio_atlas_http_access_log_enabled: bool = True
    # Phase 5 Story 2.2 Prometheus metrics and frontend RUM ingestion (ADR-012).
    radio_atlas_metrics_enabled: bool = True
    radio_atlas_metrics_token: SecretStr | None = None
    radio_atlas_rum_enabled: bool = True
    # Optional worker Prometheus scrape port (0 disables; Render workers expose no HTTP port).
    radio_atlas_worker_metrics_port: int = Field(default=0, ge=0, le=65535)
    # Phase 5 Story 2.3 OpenTelemetry distributed tracing (ADR-012).
    # Generates trace_id/span_id locally for log correlation; OTLP export runs only
    # when OTEL_EXPORTER_OTLP_ENDPOINT is configured.
    radio_atlas_tracing_enabled: bool = True
    otel_exporter_otlp_endpoint: str = ""
    radio_atlas_tracing_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    radio_atlas_database_url: str
    # Replay sessions idle this long are deleted by the worker (hourly).
    radio_atlas_replay_session_ttl_seconds: int = Field(default=86400, gt=0)
    noaa_base_url: str = "https://services.swpc.noaa.gov"
    psk_reporter_base_url: str = ""
    psk_reporter_mqtt_host: str = "mqtt.pskreporter.info"
    psk_reporter_mqtt_port: int = 1883
    # JSON list in the environment, for example:
    # PSK_REPORTER_MQTT_TOPICS='["pskr/filter/v2/+/FT8/#","pskr/filter/v2/+/FT4/#"]'
    psk_reporter_mqtt_topics: list[str] = ["pskr/filter/v2/20m/FT8/#"]
    # Raw spots older than this many days are rolled up and then deleted.
    # 0 disables retention; otherwise at least MIN_SPOT_RETENTION_DAYS. The job
    # keeps N full UTC days plus the current day.
    radio_atlas_spot_retention_days: int = 14
    # Stop storing new spots while the database is at least this many GB
    # (0 disables). Rollups and retention keep running. See Render.md.
    radio_atlas_spot_storage_limit_gb: float = 0
    # Cancel any database statement that runs longer than this (0 disables).
    # Set on the API only: worker rollups legitimately run for many minutes.
    radio_atlas_db_statement_timeout_seconds: int = Field(default=0, ge=0)
    # Connection pool sizing tuned for Render's 0.1c-256mb Postgres (Story 5.2).
    radio_atlas_db_pool_size: int = Field(default=5, ge=1, le=50)
    radio_atlas_db_max_overflow: int = Field(default=5, ge=0, le=50)
    radio_atlas_db_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    radio_atlas_db_pool_recycle_seconds: int = Field(default=1800, ge=60)
    radio_atlas_db_pool_pre_ping: bool = True
    # Log structured slow_query warnings for SQL statements over this duration (0 disables).
    radio_atlas_db_slow_query_ms: int = Field(default=500, ge=0)
    # Phase 5 Story 5.3 response caching (memory LRU+TTL by default; opt-in Redis via URL).
    radio_atlas_response_cache_enabled: bool = True
    radio_atlas_response_cache_max_entries: int = Field(default=1024, ge=16)
    radio_atlas_redis_url: str = ""
    radio_atlas_cache_ttl_statistics_seconds: int = Field(default=300, ge=1)
    radio_atlas_cache_ttl_solar_seconds: int = Field(default=60, ge=1)
    radio_atlas_cache_ttl_timeline_seconds: int = Field(default=120, ge=1)

    @field_validator("radio_atlas_spot_storage_limit_gb")
    @classmethod
    def require_non_negative(cls, value: float) -> float:
        if value < 0:
            raise ValueError("Must be 0 (disabled) or positive")
        return value

    @field_validator("psk_reporter_mqtt_topics")
    @classmethod
    def require_topics(cls, value: list[str]) -> list[str]:
        topics = [topic.strip() for topic in value if topic.strip()]
        if not topics:
            raise ValueError("At least one PSK Reporter MQTT topic is required")
        return topics

    @field_validator("radio_atlas_spot_retention_days")
    @classmethod
    def validate_retention(cls, value: int) -> int:
        if value != 0 and value < MIN_SPOT_RETENTION_DAYS:
            raise ValueError(
                f"Spot retention must be 0 (disabled) or at least {MIN_SPOT_RETENTION_DAYS} days"
            )
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
