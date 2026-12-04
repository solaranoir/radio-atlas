"""Seed the load-test database with one production-like day and 30 days of history.

Run with the database unconstrained; it takes about 15-30 minutes on 2 CPUs.

- Raw spots for ``DAY``: ``LOADTEST_SPOTS_PER_DAY`` (default 12.7 million, the
  November 2026 production average) over the five subscribed bands and FT8,
  FT4 and CW, with a daily cycle peaking at about 950,000 spots in 14:00 UTC.
  Callsigns are drawn with a skew, so a few stations are very busy and most
  are rare; receivers (skimmers) are more concentrated than senders, as on
  PSK Reporter.
- Rollups for ``DAY`` computed by the real aggregation code.
- History: band rollups and daily station rollups copied to the 29 days before
  (band counts varied), hourly station rollups to the 6 days before (what a
  7-day dashboard reads), and NOAA-like Kp every minute and solar flux daily.

The run is repeatable: it empties the tables first.
"""

from __future__ import annotations

import math
import time
from datetime import timedelta

from sqlalchemy import Table, text
from sqlalchemy.orm import Session

from app.analytics.aggregation.jobs import run_daily_aggregation, run_hourly_aggregation
from app.analytics.aggregation.station_tops import backfill_station_tops
from app.infrastructure.database.base import Base
from app.infrastructure.database.models import (
    AnalyticsBandDaily,
    AnalyticsBandHourly,
    AnalyticsStationDaily,
    AnalyticsStationHourly,
)
from benchmarks.common import DAY, engine, env_int

SPOTS_PER_DAY = env_int("LOADTEST_SPOTS_PER_DAY", 12_700_000)
SENDERS = 20_000
RECEIVERS = 4_000
HISTORY_DAYS = 29
STATION_HOURLY_HISTORY_DAYS = 6

SPOTS_SQL = text(
    """
    INSERT INTO spots (provider_id, sequence_number, sender_callsign, receiver_callsign,
                       sender_grid, receiver_grid, frequency_hz, band, mode, snr_db, observed_at)
    SELECT :provider_id,
           :first_sequence + g,
           'S' || lpad(floor(:senders * power(r.sender, 2))::int::text, 5, '0'),
           'R' || lpad(floor(:receivers * power(r.receiver, 3))::int::text, 4, '0'),
           chr(65 + floor(r.grid * 18)::int) || chr(65 + floor(r.grid * 324)::int % 18)
               || (floor(r.grid * 3240)::int % 10)::text || (floor(r.grid * 32400)::int % 10)::text,
           chr(65 + floor(r.rgrid * 18)::int) || chr(65 + floor(r.rgrid * 324)::int % 18)
               || (floor(r.rgrid * 3240)::int % 10)::text || '5',
           CASE b.band WHEN '20m' THEN 14074000 WHEN '17m' THEN 18100000 WHEN '15m' THEN 21074000
                       WHEN '12m' THEN 24915000 ELSE 28074000 END
               + CASE m.mode WHEN 'FT8' THEN 0 WHEN 'FT4' THEN 6000 ELSE -60000 END
               + floor(r.offset * 3000)::int,
           b.band,
           m.mode,
           CASE WHEN r.snr < 0.1 THEN NULL ELSE floor(-24 + r.snr * 34)::int END,
           :hour_start + (g - 1) * :step
    FROM generate_series(1, :count) AS g
    CROSS JOIN LATERAL (
        SELECT random() + 0 * g AS sender, random() AS receiver, random() AS grid,
               random() AS rgrid, random() AS offset, random() AS snr,
               random() AS band_pick, random() AS mode_pick
    ) AS r
    CROSS JOIN LATERAL (
        SELECT CASE WHEN r.band_pick < 0.55 THEN '20m' WHEN r.band_pick < 0.70 THEN '15m'
                    WHEN r.band_pick < 0.82 THEN '17m' WHEN r.band_pick < 0.94 THEN '10m'
                    ELSE '12m' END AS band
    ) AS b
    CROSS JOIN LATERAL (
        SELECT CASE WHEN r.mode_pick < 0.80 THEN 'FT8' WHEN r.mode_pick < 0.95 THEN 'FT4'
                    ELSE 'CW' END AS mode
    ) AS m
    """
)


def hourly_counts(total: int) -> list[int]:
    """A daily cycle from about 0.11x to 1.8x the mean, peaking at 14:00 UTC."""
    weights = [1 + 0.8 * math.cos(2 * math.pi * (hour - 14) / 24) for hour in range(24)]
    scale = total / sum(weights)
    return [round(weight * scale) for weight in weights]


def copy_rollups(session: Session, model: type[Base], days: int, *, jitter: bool) -> None:
    table = model.__table__
    assert isinstance(table, Table)
    columns = [c.name for c in table.columns if c.name != "id"]
    others = [c for c in columns if c != "bucket_start"]
    count = "observation_count"
    select_columns = ", ".join(
        f"round({c} * (0.75 + 0.5 * random()))::int" if jitter and c == count else c for c in others
    )
    session.execute(
        text(
            f"""
            INSERT INTO {table.name} (bucket_start, {", ".join(others)})
            SELECT bucket_start - make_interval(days => d), {select_columns}
            FROM {table.name}, generate_series(1, :days) AS d
            WHERE bucket_start >= :day AND bucket_start < :day + interval '1 day'
            """
        ),
        {"days": days, "day": DAY},
    )


def main() -> None:
    started = time.monotonic()
    db = engine()
    with Session(db) as session:
        session.execute(
            text(
                "TRUNCATE spots, solar_conditions, analytics_band_hourly, analytics_band_daily, "
                "analytics_station_hourly, analytics_station_daily, "
                "analytics_station_top_hourly, analytics_station_top_daily, spot_retention_days, "
                "replay_sessions, providers RESTART IDENTITY CASCADE"
            )
        )
        session.execute(text("SELECT setseed(0.42)"))
        spot_provider = session.execute(
            text(
                "INSERT INTO providers (name, display_name, provider_type, enabled) "
                "VALUES ('psk_reporter', 'PSK Reporter', 'spot', true) RETURNING id"
            )
        ).scalar_one()
        solar_provider = session.execute(
            text(
                "INSERT INTO providers (name, display_name, provider_type, enabled) "
                "VALUES ('noaa', 'NOAA SWPC', 'solar', true) RETURNING id"
            )
        ).scalar_one()
        session.commit()

        sequence = 0
        for hour, count in enumerate(hourly_counts(SPOTS_PER_DAY)):
            session.execute(
                SPOTS_SQL,
                {
                    "provider_id": spot_provider,
                    "first_sequence": sequence,
                    "senders": SENDERS,
                    "receivers": RECEIVERS,
                    "hour_start": DAY + timedelta(hours=hour),
                    "step": timedelta(hours=1) / count,
                    "count": count,
                },
            )
            session.commit()
            sequence += count
            print(f"spots hour {hour:02d}: {count:,} ({time.monotonic() - started:.0f} s)")

        for hour in range(24):
            run_hourly_aggregation(session, bucket_start=DAY + timedelta(hours=hour))
            session.commit()
            print(f"rollup hour {hour:02d} ({time.monotonic() - started:.0f} s)")
        run_daily_aggregation(session, bucket_start=DAY)
        session.commit()

        copy_rollups(session, AnalyticsBandHourly, HISTORY_DAYS, jitter=True)
        copy_rollups(session, AnalyticsBandDaily, HISTORY_DAYS, jitter=True)
        copy_rollups(session, AnalyticsStationDaily, HISTORY_DAYS, jitter=False)
        copy_rollups(session, AnalyticsStationHourly, STATION_HOURLY_HISTORY_DAYS, jitter=False)
        session.execute(
            text(
                """
                INSERT INTO solar_conditions
                    (provider_id, observation_type, observed_at, value, data)
                SELECT :provider, 'kp_index', t,
                       round((2 + 1.5 * sin(extract(epoch FROM t) / 86400.0)
                              + random())::numeric, 2), '{}'::jsonb
                FROM generate_series(:start, :end, interval '1 minute') AS t
                """
            ),
            {
                "provider": solar_provider,
                "start": DAY - timedelta(days=HISTORY_DAYS),
                "end": DAY + timedelta(days=1) - timedelta(minutes=1),
            },
        )
        session.execute(
            text(
                """
                INSERT INTO solar_conditions
                    (provider_id, observation_type, observed_at, value, data)
                SELECT :provider, 'solar_flux', t,
                       round((150 + 20 * random())::numeric, 1), '{}'::jsonb
                FROM generate_series(:start, :end, interval '1 day') AS t
                """
            ),
            {
                "provider": solar_provider,
                "start": DAY - timedelta(days=HISTORY_DAYS) + timedelta(hours=20),
                "end": DAY + timedelta(hours=20),
            },
        )
        session.commit()
        # Leaderboards for the copied buckets, as the worker's backfill would build them.
        backfill_station_tops(session, max_hourly=24 * HISTORY_DAYS, max_daily=HISTORY_DAYS)
        print(f"history copied ({time.monotonic() - started:.0f} s)")

    with db.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.execute(text("VACUUM ANALYZE"))
        rows = connection.execute(
            text(
                """
                SELECT relname, n_live_tup, pg_size_pretty(pg_total_relation_size(relid))
                FROM pg_stat_user_tables WHERE n_live_tup > 0
                ORDER BY pg_total_relation_size(relid) DESC
                """
            )
        ).all()
        size = connection.execute(
            text("SELECT pg_size_pretty(pg_database_size(current_database()))")
        ).scalar_one()
    for name, live, pretty in rows:
        print(f"{name:32} {live:>12,} {pretty:>10}")
    print(f"database {size}; seeded in {time.monotonic() - started:.0f} s")


if __name__ == "__main__":
    main()
