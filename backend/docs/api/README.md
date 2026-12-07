# API Reference

All endpoints except health checks are under `/api/v1`. When the API is running, the generated
OpenAPI document is at `/openapi.json` and interactive documentation at
`/docs`. The pages below add behaviour, examples and errors that the schema
doesn't show.

| Endpoints | Reference |
| --- | --- |
| `GET /observations`, `/solar-conditions`, `/stations` | [`API_Examples.md`](./API_Examples.md) |
| `GET /statistics/bands`, `/statistics/stations`, `/statistics/solar-correlation` | [`Statistics_API.md`](./Statistics_API.md) |
| `POST /replay/sessions`, `GET`/`PATCH /replay/sessions/{id}`, `WS /replay/sessions/{id}/stream` | [`Replay_API.md`](./Replay_API.md) |
| `GET /timeline` | [`Timeline_API.md`](./Timeline_API.md) |
| `GET /anomalies`, `/anomalies/{id}`, `/anomalies/{id}/observations` | [`Anomaly_API.md`](./Anomaly_API.md) |
| `POST /qso-stories`, `GET /qso-stories/{id}` (off by default) | [`QSO_Story_API.md`](./QSO_Story_API.md) |
| `GET /forecasts/bands`, `/forecasts/stations` | [`Forecast_API.md`](./Forecast_API.md) |
| `GET /health/replay` (not under `/api/v1`) | [`Replay_Monitoring.md`](../architecture/Replay_Monitoring.md) |
| `GET /health`, `/health/noaa`, `/health/psk-reporter` (not under `/api/v1`) | OpenAPI only |

## Conventions

- **Time.** Timestamps are ISO 8601 UTC. Send them with a timezone (`Z` or
  an offset); request bodies reject timestamps without one. Ranges include
  `start_time` and exclude `end_time`.
- **Errors.** Errors use `{"error": {"code": "...", "message": "..."}}`;
  validation errors (422 `validation_error`) add `details`.
- **Pagination.** List endpoints take `limit` and `offset`; the timeline
  pages its events with an opaque cursor.
- **Examples.** The Phase 3 pages show responses captured from the API
  running against synthetic data, not production data.
