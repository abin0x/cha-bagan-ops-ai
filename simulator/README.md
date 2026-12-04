# Payments simulator

A payments service that fails the way real ones do, so the platform can be checked against incidents nobody scripted for it. No card, money or payment gateway is involved.

```
traffic ──▶ gateway-edge ──▶ payments-api sidecar ──▶ payments-api pods ──▶ Envoy pool ──▶ ledger-service pods
               (edge)        (local rate limit)      (stable + canary)     (connections,     (capacity, readiness,
                                                                              pending queue)     OOM, crash loops)
```

It emits what a real mesh and cluster would:

- **Metrics** on `/metrics`: Istio, Envoy and kube-state names.
- **Logs and traces** for a budgeted sample of failures, sent as OTLP.
- **Change events** as JSONL: Git commits, GitOps syncs, Kubernetes audit entries and feature-flag flips, in the format the backend's live change feed reads.

Requires Node 20 or later. There are no packages to install.

## Run it

```bash
node simulator/payments.mjs        # control page: http://127.0.0.1:18080
```

Everything can be driven from the control page:

| Part | What it does |
|---|---|
| Traffic | Start/stop, rate, **Steady** or **Realistic day** shape; send one random payment or a burst of 50 |
| KPIs | Throughput, success rate, platform failures (5xx, burn the budget), rate-limited (429), p95 latency |
| Request path | Edge, payments-api (with canary), connection pool gauges, ledger pod states, and one sentence on what the dashboard shows |
| Signals | The last 10 s of the evidence the backend reads: response flags `UO` `UH` `UC` `URX` `RL`, 503 from ledger, 500 from payments-api |
| Outcomes per second | Succeeded, declined, rate-limited, failed, last 60 s |
| Incidents · Scenarios | Seven real-world failure patterns; Restore everything |
| Incidents · Blind drill | A random scenario at a random moment, hidden, with noise; reveal for the score |
| Live payments | The last 40 payments; click one for the request, response, pod, version and trace id |
| Change feed | Every change with its source, author, message and diff; **Revert** on any change |

The same from a terminal:

```bash
node simulator/traffic.mjs                    # 100 random payments/s from outside (Ctrl+C to stop)
node simulator/fault.mjs list                 # the scenarios
node simulator/fault.mjs pool-cap             # run one
node simulator/fault.mjs drill                # blind drill
node simulator/fault.mjs changes              # the change feed
node simulator/fault.mjs revert <change-id>   # revert one change
node simulator/fault.mjs reveal               # the drill's answer and score
node simulator/fault.mjs restore              # back to the starting values
```

## What makes it behave like production

- **Random payments.** Every request is drawn fresh ([random-payment.mjs](random-payment.mjs)): its own customer, merchant, long-tailed BDT amount, method (card, bKash, Nagad, bank, QR), city, channel and device, idempotency key and trace id. No two repeat.
- **Declines are not failures.** About 2–3% are declined (insufficient funds, risk blocked and so on), more for large amounts. A decline is HTTP 402: the platform worked, so it does not burn the error budget.
- **Latency has a tail.** The ledger answers with a long-tailed distribution (median 150 ms, p95 about 230 ms), so a healthy service meets the 300 ms objective and a slow one visibly does not.
- **Capacity is finite.** Three ledger pods absorb about 90 concurrent calls. Past that they slow down and then shed load with 503, so retries and traffic spikes can tip a degraded service into an outage.
- **Pods are real enough.** Ledger pods roll out one by one on a deploy. Under a low memory limit they are OOMKilled, back off (10 s, 20 s, 40 s, 60 s) in CrashLoopBackOff, and reset the requests they held. With none ready, the proxy answers `UH`.
- **Traffic has a shape.** *Realistic day* rises and falls over a compressed 10-minute day, with noise and occasional flash-sale spikes.
- **There is background noise.** A small rate of ledger errors exists on a healthy day, as it does in real life.
- **Changes look real.** Configuration changes are Git commits applied by GitOps a few seconds later. Canary weight steps are Kubernetes audit events from the rollout controller. Flags are flag flips. A dependency going bad leaves no change event at all.

## Scenarios

| Id | Pattern | What the platform should conclude |
|---|---|---|
| `pool-cap` | A tuning PR copies staging connection-pool limits (12 / 6) into production | `connection_pool_overflow`: 503 `UO`, overflow counters rising; roll back the DestinationRule change |
| `bad-canary` | Release 2.14.0 has a bug; the rollout moves canary 10% → 25% → 50% with no analysis | Failures only on the canary (500 from payments-api); abort the rollout or revert the image |
| `rate-limit` | A bot-traffic rate limit is set below real peak, then a campaign doubles traffic | `local_rate_limit`: 429 `RL`; roll back the EnvoyFilter change |
| `ledger-outage` | The ledger's database fails over; a harmless ledger timeout change landed just before | `upstream_error`, **no** configuration cause; rule out the timeout change, escalate |
| `retry-storm` | Retries raised to 3, then the ledger degrades; retries multiply the load | `upstream_error` amplified by `retry_amplification`; revert retries, escalate the ledger |
| `oom-crashloop` | A cost review cuts ledger memory 512Mi → 128Mi; pods are OOMKilled and crash-loop | `pod_crash` (restarts rising, ready 0) with `UC` / `UH`; revert the memory change |
| `slow-ledger` | A slow query triples ledger response time; nothing fails | Latency SLO burn with no error and no configuration cause; escalate |

## Blind drill

The real test is an incident nobody announced. A drill:

1. Picks a scenario at random (or the one you choose) and starts it 20–60 s later without saying which.
2. Lands one or two harmless changes before it and one after: a log level, a feature flag, another service's release, an HPA tweak, or a different object's outlier setting. The platform has to tell the cause from the noise.
3. Hides the configuration panel and locks the scenario list.
4. Measures customer impact itself: 5xx above 1%, 429 above 2% or p95 above 300 ms. Recovery is 30 s back under those limits.
5. Records every revert and whether it hit the cause.

**Reveal** shows the scenario, the expected answer, which changes were the cause and which were noise, time to impact, time to recover, and right versus wrong reverts.

## Run it with the platform

`docker-compose.simulator.yml` adds the simulator to the platform and telemetry stacks:

- **Simulator:** runs in place of the probe on port 18080.
- **Collector:** scrapes the simulator and receives its logs and traces.
- **APIs and worker:** read live telemetry for `payments-api` and the change feed, using [backend/ports.simulator.yaml](backend/ports.simulator.yaml), whose metric allowlist matches everything the simulator exports.

```bash
docker compose -f docker-compose.yml -f docker-compose.telemetry.yml -f docker-compose.simulator.yml up -d --build
```

Then start traffic and a drill on the control page, and open the incident console (http://localhost:3000/incidents). The console should open an incident, name the cause (or say there is none) and propose the fix. Revert from the simulator's change feed, and the drill's report says whether that was the right call.

Known limit: the backend's live adapter reads no per-request observations yet, so it cannot confirm that failures are canary-dominant. Until it does, `bad-canary` can be found from logs and spans (`deployment.track=canary`) but not attributed as `canary_failure`.

## Telemetry details

- **Labels:** every series carries `service_name="payments-api"`, which the backend's Prometheus selector requires. Destination series also carry `pod`, `destination_version` and `destination_workload`.
- **Log budget:** failure logs and traces are capped by `SIM_LOGS_PER_HOUR` (default 180, with a burst of 15), because the backend refuses windows with more than 250 logs.
- **Log attributes:** each log carries `response_flags`, `k8s.pod.name` and `deployment.track` as attributes.
- **Traces:**
  - **Failed payments:** a payments-api SERVER span and a CLIENT span to the ledger.
  - **Ledger 503s:** an additional ledger SERVER span marked as the error.
  - **Canary bugs:** a payments-api SERVER span alone, so it is the deepest failing span.

## Environment

| Variable | Default | |
|---|---|---|
| `SIM_PORT`, `SIM_BIND` | `18080`, `127.0.0.1` | where the service listens |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | Collector OTLP HTTP endpoint; unset means no logs or traces are exported |
| `SIM_CHANGE_DIR` | `simulator/changes` | change feed directory |
| `SIM_SYNC_DELAY_MS` | `5000` | delay between a commit and its GitOps sync |
| `SIM_LOGS_PER_HOUR` | `180` | failure logs (and their traces) exported per hour |
| `SIM_BACKEND_ORIGIN` | `http://127.0.0.1:8080` | backend whose `/status` the control page shows |
| `SIM_CONSOLE_URL` | `http://localhost:3000/incidents` | where "Open incident console" goes |
| `SIM_TARGET` | `http://127.0.0.1:18080` | used by `traffic.mjs` and `fault.mjs` |
