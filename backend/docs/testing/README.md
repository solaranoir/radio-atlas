# Test Plans

| Subsystem | Plan |
|---|---|
| Statistics engine (rollups, retention, statistics API) | [`Statistics_Test_Plan.md`](./Statistics_Test_Plan.md) |
| Replay engine (sessions, streaming, API) | [`Replay_Test_Plan.md`](./Replay_Test_Plan.md) |
| Anomaly detection (baselines, scoring, API) | [`Anomaly_Detection_Test_Plan.md`](./Anomaly_Detection_Test_Plan.md) |
| Timeline API | [`Timeline_Test_Plan.md`](./Timeline_Test_Plan.md) |
| Frontend integration (timeline, replay on the globe, anomalies, dashboard) | [`Frontend_Integration_Test_Plan.md`](./Frontend_Integration_Test_Plan.md) |

Performance: [`Load_Test_Baselines.md`](./Load_Test_Baselines.md) (Story 8.3 load
tests at Render's plan limits, with results and how to rerun them).

Background notes: [`Timeline_Frontend.md`](./Timeline_Frontend.md) (timeline UI
design decisions) and [`Timeline_Story_4_4.md`](./Timeline_Story_4_4.md).

Each plan lists its scope, the risks it guards against, the tests that cover
each requirement, known gaps, how to run the tests in Docker, and exit
criteria.
