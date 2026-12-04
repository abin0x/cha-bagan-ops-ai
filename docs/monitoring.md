# Commander monitoring

Run the app, signal stack and monitoring overlay in one Compose project. Use the repository's local environment and the [live telemetry setup](../README.md). Add the `controlled-recovery` profile if exercising the controlled controller.

```sh
docker compose -f docker-compose.yml -f docker-compose.telemetry.yml -f docker-compose.monitoring.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.telemetry.yml -f docker-compose.monitoring.yml logs -f alert-receiver
```

The local receiver logs firing and resolved notifications without sending them to an external service. `promtool test rules deploy/telemetry/platform-alerts.test.yaml` exercises all five alert rules. [Prometheus alerts](http://127.0.0.1:9090/alerts)

| Alert | Trigger and recovery |
| --- | --- |
| `ChaBaganCommanderUnavailable` | Both replica scrapes fail or neither replica can reach PostgreSQL. Recovers after a healthy replica can read the shared store. |
| `ChaBaganWorkerStalled` | Both replicas read the same PostgreSQL heartbeat. An external Prometheus clock compares its age with the worker staleness limit. Recovers on the next fresh heartbeat. |
| `ChaBaganWorkerBacklog` | At least one reasoning job remains queued and the oldest has been queued for more than 30 seconds. Recovers when no queued job exceeds that age. |
| `ChaBaganControllerDrift` | The independently read controlled Git controller's applied revision differs from an approved merge for at least 20 seconds. An unreadable observation is counted separately. Recovers once the observed revision matches. |
| `ChaBaganPairedSloBurn` | Both covered windows on one API scrape satisfy the configured live SLO threshold for the same tier. The alert labels preserve the tier's page or ticket action. |

To reproduce the worker check, stop `worker` in that Compose project and keep both API replicas up. After the heartbeat deadline and alert hold, verify `ChaBaganWorkerStalled` in Prometheus and a firing notification in the receiver. Confirm `/readyz` still reports `ready` with `worker` degraded. Start the worker and look for a new heartbeat and a resolved notification. Capture the timestamps and both notification entries for the run record.

`/metrics` exposes aggregate heartbeat, queue, retry, failure, budget and controller readings. `/metrics/slo` reads only the configured live source and uses its covered-window policy. It omits a window's breach sample when traffic or coverage is insufficient. Source and coverage metrics distinguish an unavailable or incomplete reading from measured recovery. The stock Collector probe produces a telemetry continuity counter. To exercise paid-journey burn, configure a monitored workload emitting the counters declared by the SLO policy and include those names in the live adapter's metric allowlist.

Set `PLATFORM_OTLP_ORIGIN=http://collector:4318` to export commander stage, telemetry query, Git tool and model spans. The trace queue is bounded and a Collector failure leaves the operator workflow running. Trace fields identify timings and status while excluding customer data and model payloads. The native `--with-django` check looks for a correlated commander stage and tool trace in Tempo.
