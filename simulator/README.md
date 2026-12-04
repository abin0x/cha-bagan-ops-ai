# Payments simulator

A fake payments service, a traffic generator and fault injection, for checking the platform against something that fails for real. No card, money or payment gateway is involved.

```
traffic.mjs ──100/s──▶ payments-api ──connection pool──▶ ledger-service (simulated)
                           │
                           ├─ /metrics   Istio/Envoy-shaped counters and latency histogram
                           ├─ OTLP       logs and spans for a sample of failed payments
                           └─ changes/   git, gitops and k8s_audit events for every config change
```

Node 20 or later, no packages to install.

## Run it on its own

```bash
node simulator/payments.mjs                 # service and control page: http://127.0.0.1:18080
node simulator/traffic.mjs                  # 100 payments per second until Ctrl+C
node simulator/fault.mjs pool-cap           # maxConnections 200 → 20: failures start
node simulator/fault.mjs restore            # back to the starting values: failures stop
```

`traffic.mjs` prints one line per second:

```
19:13:36  sent  108  ok   49  failed   28   36.4%  ███████████···················  p95 436 ms
```

Options:

- `--rps 200` sets the rate.
- `--duration 60` stops after that many seconds.
- `--target http://host:18080` sends to another address.

## Faults

Each fault is committed as a change (a Git event at once, then a GitOps sync event after `SIM_SYNC_DELAY_MS`, 5 s by default). It only takes effect at the sync, as a real rollout would. The control page at `/` has the same faults as buttons.

| Command | Change | What you see |
|---|---|---|
| `pool-cap` | DestinationRule `maxConnections` 200 → 20, `http1MaxPendingRequests` 1024 → 10 | 25–40% of payments fail with 503 and response flag `UO`; `envoy_cluster_upstream_rq_pending_overflow` rises |
| `ledger-errors` | ledger-service answers 503 on 30% of calls | About 30% of payments fail. No config change explains it, so this is a dependency fault |
| `retries` | VirtualService `retries.attempts` 0 → 2 | With ledger errors on, customer failures drop, but ledger calls and latency rise (retry amplification) |
| `ledger-slow` | ledger latency 240 → 600 ms | p95 latency crosses the 300 ms latency SLO, and the pool fills up |
| `restore` | every value back to where it started | Recovery |
| `set <knob> <value>` | one knob: `maxConnections`, `http1MaxPendingRequests`, `retryAttempts`, `ledgerErrorRate`, `ledgerLatencyMs` | |
| `status` | config, pending changes, last 60 s | |

Over HTTP: `POST /faults` with `{"preset":"pool-cap"}` or `{"knob":"maxConnections","value":20}`. `GET /state` returns the same numbers the control page shows.

## What the service sends

**Metrics** (`GET /metrics`, every series labelled `service_name="payments-api"`):

- `istio_requests_total`, inbound (`reporter="destination"`) and to the ledger (`reporter="source"`), with `response_code` and `response_flags`
- `istio_request_duration_milliseconds_bucket`
- `envoy_cluster_upstream_rq_pending_overflow`, `envoy_cluster_upstream_rq_retry`, `envoy_cluster_upstream_cx_active`

**Logs and traces:** when `OTEL_EXPORTER_OTLP_ENDPOINT` is set, failed payments are sent to the Collector as OTLP logs and spans that share a trace id. They are capped by `SIM_LOGS_PER_SECOND` (0.5 by default), so one window stays under the backend's limit on logs.

**Changes:** JSONL files in `SIM_CHANGE_DIR` (default `simulator/changes/`), in the format the backend's live change feed reads:

- `git.jsonl`
- `gitops.jsonl`
- `k8s_audit.jsonl`
- `feature_flag.jsonl`

## Run it with the platform

`docker-compose.simulator.yml` adds the simulator to the platform and telemetry stacks:

- **Simulator:** runs in place of the probe on port 18080.
- **Collector:** scrapes the simulator and receives its logs and traces.
- **APIs and worker:** read live telemetry for `payments-api` and the change feed, using [backend/ports.simulator.yaml](backend/ports.simulator.yaml).

```bash
docker compose -f docker-compose.yml -f docker-compose.telemetry.yml -f docker-compose.simulator.yml up -d --build
node simulator/traffic.mjs
node simulator/fault.mjs pool-cap
```

Wait for the error budget to burn. The incident should then name the `maxConnections` change as the cause and propose rolling it back. Run `restore` (or approve the rollback) to watch the service recover.

## Environment

| Variable | Default | |
|---|---|---|
| `SIM_PORT`, `SIM_BIND` | `18080`, `127.0.0.1` | where the service listens |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | Collector OTLP HTTP endpoint; unset means no logs or traces are exported |
| `SIM_CHANGE_DIR` | `simulator/changes` | change feed directory |
| `SIM_SYNC_DELAY_MS` | `5000` | delay between commit and GitOps sync |
| `SIM_LOGS_PER_SECOND` | `0.5` | failed-payment logs exported per second |
| `SIM_TARGET` | `http://127.0.0.1:18080` | used by `traffic.mjs` and `fault.mjs` |
