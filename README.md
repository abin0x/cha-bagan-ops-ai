# CHA-BAGAN OPS AI

An incident commander for a service mesh: it decides whether an SLO is really burning, attributes the failure to a specific configuration change, proposes a safe recovery action, and waits for a human when one owns the outcome.

Built for the AI Builders Hackathon 2026 Grand Finale (challenge "CHA-BAGAN OPS AI").

The Investigator and Recovery Planner run as Django worker jobs. Luna investigates first. A grounded finding goes directly to the Sol Recovery Planner. If Luna is stuck, the Sol Investigator gets one higher-context attempt. If it also fails to establish a cause, a named operator can help. The Django operator workspace can also run an opt-in controlled Git recovery for corrected Case A.

Advanced fixtures I–Q and the ten variants support saved rules-based investigations. Case R uses the same PostgreSQL-backed worker to replay model failures and record which guardrails held or escalated. The release includes incident lifecycle replay, shared command receipts, the last valid SLO policy on a rejected reload, and optional local telemetry and platform monitoring.

| Entry point | What to use it for |
| --- | --- |
| [Django operator workspace](http://localhost:8080/operator) | Named sign-in, investigation and review, stop and takeover controls, and the opt-in Case A recovery through H3. |
| [Main Next.js console](frontend/README.md) | Run the full mock walkthrough locally, or view Django-backed SLO, diagnosis, observations, revisions, services and health. Use the Django operator workspace for signed-in changes. |
| [Read-only fixture console](apps/web/README.md) | Run the standalone incident and recovery comparison at `/incidents?mode=fixture` with its bundled sample projections. |

PostgreSQL stores versioned procedures, full-text documents and 384-dimensional pgvector embeddings. Both roles can retrieve approved lessons. Compose starts in shadow mode so operators can examine retrieval before enabling guidance. [Lesson retrieval and promotion](docs/lesson-retrieval.md)

See the [API contract](docs/api.md) for current route coverage and the [architecture notes](docs/architecture/README.md) for the running topology and design background.

## Setup from a clean clone

The core stack needs Git and Docker Desktop or Docker Engine with the Compose plugin. The two Next.js consoles run separately and use the Node versions documented below.

1. Clone and enter the repository.

   ```bash
   git clone https://github.com/abin0x/cha-bagan-ops-ai.git
   cd cha-bagan-ops-ai
   ```

2. Create `.env` from the example (`copy .env.example .env` on Windows) and set the required database and Django values.

   ```bash
   cp .env.example .env
   ```

   | Variable | Value |
   |---|---|
   | `DB_PASSWORD` | Any password; PostgreSQL is created with it on first start |
   | `DB_NAME`, `DB_USER` | Keep the values from the example, or choose your own |
   | `DJANGO_SECRET_KEY` | Any long random string |
   | `OPENAI_API_KEY` | Supply a project key for hosted investigations. The scripted walkthrough runs locally with the example placeholder. |
   | `OPENAI_INVESTIGATOR_MODEL`, `OPENAI_FALLBACK_MODEL`, `OPENAI_PLANNER_MODEL` | Configure the first Investigator, fallback Investigator and Planner respectively. Choose IDs available to your provider project with Responses structured output support. `OPENAI_MODEL` configures the historical baseline. |
   | `OPENAI_SERVICE_TIER` | The blank default uses the project's configured tier. Model receipts record the tier returned by the provider when supplied. |

   There are no built-in defaults for the password or the secret key: if `DB_NAME`, `DB_USER`, `DB_PASSWORD` or `DJANGO_SECRET_KEY` is missing or still `CHANGE_ME`, the stack stops at start with a message naming the variable.

   `.env` is ignored by Git. Never commit it.

3. Start the stack. The first start builds the image and applies the database migrations.

   ```bash
   docker compose up -d --build
   ```

4. Check that it is up.

   ```bash
   curl http://localhost:8080/readyz
   ```

   The answer has `"status": "ready"`. Repeat the call and the `X-Instance` response header alternates between `api1` and `api2`.

| Address | What |
|---|---|
| http://localhost:8080 | HAProxy in front of the Django replicas. The indicator is at `/` and the signed-in workspace is at `/operator`. |
| http://localhost:8404 | HAProxy status page: which instances are in rotation |
| http://localhost:8001, http://localhost:8002 | Each API instance directly |
| `localhost:55432` | PostgreSQL, for running the tests from the host |

Open http://localhost:8080/ for the indicator page: pick a dataset and see the user-visible error rate, what each exclusion rule removed, the four-tier burn ladder and the rate minute by minute.

| Endpoint | What |
|---|---|
| `GET /` | Indicator page (server-rendered; the browser calculates nothing) |
| `GET /api/datasets` | Datasets found by listing the fixture directory |
| `GET /api/datasets/<set>/<name>/slo` | Indicator, exclusions, ladder and timeline as JSON. `?objective=0.99` evaluates under another objective; `?as_of=<ISO time>` shows what was known at an earlier moment |
| `GET /api/datasets/<set>/<name>/services` | One entry per service in the dataset directory: its SLO when it is on the edge path, its internal metrics otherwise |
| `GET /api/datasets/<set>/<name>/diagnosis` | Severity, attribution with evidence, ruled-out changes and gaps, retry amplification, and the proposed plan with its output check. Nothing is executed |
| `GET /services`, `/slo`, `/observations`, `/revisions` | Read paths of the suggested API; see `docs/api.md` |
| `GET /healthz` | The process is alive |
| `GET /readyz` | Ready to serve; fails only when the database is unreachable, and lists other problems under `degraded` |
| `GET /status` | Which adapter each port uses |

### Run a console

Run the main console with Node 22 (`>=22.12 <23`). The default development run starts a mock API with demo roles and data.

```sh
cd frontend
npm ci
npm run dev
```

For Django reads, start the core stack and run `npm run dev:web` from `frontend/` with `CHABAGAN_API_ORIGIN=http://localhost:8080` in the environment. For a production build of the console, set the same variable before both `npm run build` and `npm run start` because the browser rewrites are resolved at build time. The **Agent & guardrails** page links to Django's `/operator` when local ingress is enabled. Set `CHABAGAN_BACKEND_ORIGIN` before building if that Django endpoint is hosted at another address. For same-origin Django forms proxied through Next.js, set `CSRF_TRUSTED_ORIGINS` on Django to include the console origin. The local defaults already cover `localhost:3000` and `127.0.0.1:3000`.

The standalone fixture console uses Node 24.12.0 and npm 11.6.2. Run it from the repository root in a separate terminal or stop the main console first, since both use port 3000 by default.

```sh
cd apps/web
npm ci
npm run build
npm run start
```

Open [the fixture incident queue](http://localhost:3000/incidents?mode=fixture). Preserve `mode=fixture` in shared URLs. The bare root opens the live mode, which requires a compatible FastAPI backend and session. The FastAPI test adapter in `apps/web/infra/` is an acceptance harness with disposable state.

### Run the corrected A handoff

1. Start the stack with the worker credentials configured. Create a named operator in an interactive terminal. The command prompts for a password.

   ```sh
   docker compose exec api1 python manage.py create_operator alice --role sre
   ```

   To give a separate reviewer access to payment incidents, create their account with `--role owner --service payments-api`. For a native installation run `python manage.py migrate` in `backend/`, create the account there, and start `python manage.py run_worker`. The worker reads its OpenAI settings from the project's ignored `.env`. Values set in the worker process environment take precedence. Restart the native worker after editing the file, or run `docker compose up -d --build worker` with Compose.

   Set `OPENAI_INVESTIGATOR_MODEL`, `OPENAI_FALLBACK_MODEL` and `OPENAI_PLANNER_MODEL` to structured-output models available to your project. The example maps Luna to initial diagnosis and Sol to fallback and planning. The worker saves the reported model, service tier, input/output usage and verdict for each call.

2. Open [the Django operator workspace](http://localhost:8080/operator), sign in as the SRE and start `corrected/scenario-A`. The default cutoff is 02:05 Bangladesh time and the covered five-minute window contains 4,260 failures in 30,000 eligible payments. An earlier cutoff creates a separate snapshot. At 02:01 the Investigator cannot cite totals that first become available at 02:05.

3. Open the finding and inspect its citations, owner and alternative explanation. The worker validates a supported finding and queues one Planner job for that revision. When both Investigator attempts are inconclusive, H1 lets a named SRE or scoped owner supply an evidence-backed correction. The covered 14.2% failure rate keeps the job at P1. Refreshing the incident reopens the stored proposal, including its target, field values, expected payment signal, verification and contingency.

Check `worker.openai_configuration` on `/status` to see whether a recent worker heartbeat reported a key and model. The incident records the result of each model attempt.

The handoff integration test uses PostgreSQL and simulated OpenAI HTTP responses. The paid acceptance tests use the worker's configured OpenAI project and a pytest test database. They check both hosted roles, the early-cutoff evidence request, and the full controlled recovery through H3. On PowerShell, run the following from `backend/`.

```powershell
$env:RUN_LIVE_OPENAI = "1"
python -m pytest -q -m live_openai
Remove-Item Env:RUN_LIVE_OPENAI
```

### Compare agent runs

For a keyless walkthrough, sign in at `/operator`, select `corrected/scenario-A` with its default cutoff, and choose **Scripted Case A**. The worker runs Luna’s evidence request, a Sol rescue and a Sol planning job. The incident page shows the measurement, model stages and lesson lookups. The replay stops at a proposal and its receipts identify every answer as scripted.

Run these commands from `backend/` or prefix them with `docker compose exec worker` in the repository root.

```sh
python manage.py evaluate_routing
python manage.py agent_scorecard INCIDENT_UUID [ANOTHER_INCIDENT_UUID ...]
```

The routing comparison feeds the same snapshots to Luna alone, Sol alone and the conditional cascade. Its default scripted development controls exercise the worker validators. For a model-backed comparison, pass `--provider openai` and optionally `--cases path/to/suite.json --repeats 3`. That mode makes provider calls. The grader alone sees expected outcomes. The scorecard divides measured tokens across all attempts by distinct independently verified recoveries. Missing metering produces a lower bound. An optional `--prices rates.json` accepts a USD rate card with a `version` and `models[served_model][served_tier]` containing `input`, `cached_input` and `output` prices per million tokens.

### Verify the local telemetry pipeline

Run the standalone telemetry project from the repository root with Docker Compose and Python 3.10 or newer.

```sh
docker compose -f docker-compose.telemetry.yml up -d
python tools/telemetry/check.py
```

The check waits for a baseline scrape and submits one synthetic request to the probe on port 18080. It expects a new counter value in Prometheus on port 9090, the matching OTLP log in Loki on port 3100 and the correlated span in Tempo on port 3200. The log and span must resolve to the same probe and trace IDs. Prometheus scrapes the Collector exporter, and the Collector scrapes the workload's `/metrics` endpoint. The workload sends logs and traces to the Collector's OTLP HTTP receiver on port 4318.

This is a local Compose project with loopback host bindings and its own storage volumes. Inspect the services with `docker compose -f docker-compose.telemetry.yml logs` and stop them with `docker compose -f docker-compose.telemetry.yml down`. The check exits nonzero if a required signal is missing.

To run Django and telemetry on the same Compose network, set `PORTS_CONFIG=/app/config/ports.live.yaml` in the local `.env`, then run `docker compose -f docker-compose.yml -f docker-compose.telemetry.yml up -d --build`. The live profile uses the Compose service names for the signal endpoints, and `LIVE_PROMETHEUS_ORIGIN`, `LIVE_LOKI_ORIGIN` and `LIVE_TEMPO_ORIGIN` override them. `GET /api/datasets` adds `live/cha-bagan-probe` alongside the fixtures. Run `python tools/telemetry/check.py --app http://127.0.0.1:8080` to verify the probe through Django and see the sample's trace ID. The response from `/observations` reports fresh, stale or missing metrics and joins Loki and Tempo records for the requested trace. The probe establishes signal delivery. Payment SLOs need a workload that supplies the configured payment counters. See [platform monitoring](docs/monitoring.md) for the separate alerting overlay.

The live profile uses `covered_v1`, which requires complete paired-window coverage and `min_window_requests` eligible requests per window. Fixture replays use the declared profile in `backend/config/slo.yaml`. For local change evidence, point `LIVE_CHANGE_DIRECTORY` at a directory of `git.jsonl`, `gitops.jsonl`, `k8s_audit.jsonl` and `feature_flag.jsonl` files. Each line contains `id`, offset-aware `at`, optional `available_at`, and normalized `attributes`. Scope the directory to the configured workload. Missing feeds are recorded as missing evidence.

With the pinned native binaries and the backend's Python dependencies installed, the native runner supports `--with-django` and `--collector-outage`. The latter stops its own Collector for 90 seconds, checks stale evidence through Django, and verifies a fresh sample after recovery.

On Windows, the same check can use the pinned native executables. Extract the Windows AMD64 releases under `backend/var/telemetry-runtime` and run `python tools/telemetry/check_native.py`. The runner starts all four services and the probe on loopback, saves logs under the runtime directory and shuts down its processes when the check finishes. [Collector Contrib 0.128.0](https://github.com/open-telemetry/opentelemetry-collector-releases/releases/tag/v0.128.0) · [Prometheus 3.5.0](https://github.com/prometheus/prometheus/releases/tag/v3.5.0) · [Loki 3.5.12](https://github.com/grafana/loki/releases/tag/v3.5.12) · [Tempo 2.8.2](https://github.com/grafana/tempo/releases/tag/v2.8.2)

### Run an advanced investigation

1. Start PostgreSQL, Django and the worker. Sign in at `/operator` as an on-call SRE using the account setup above.
2. Select an `advanced/` or `variants/` dataset. An optional `as_of` timestamp selects the evidence cutoff. The default is the dataset's final decision time.
3. Open the saved investigation after the worker finishes. Inspect its severity, evidence citations, candidate changes, availability and latency, and any evidence request. For example, J records a measured within-objective result, L identifies a dependency, and P asks for missing change evidence.
4. Confirm a supported finding or record a cited correction or decline. The named review stays in the incident history. This rules workflow stops at investigation and review.

The five-minute impact uses complete adjacent counter samples. The supplied series end one sample before the exclusive window end, so the final snapshot typically covers four of the five minutes. The longer diagnosis evaluates the recorded history separately. Use the PostgreSQL-backed `tests/integration/test_investigator_handoff.py` suite to exercise the saved path for all nine cases and ten variants.

#### Case J · A healthy service with a failing merchant

Set the following entry in the repository's `.env`, then run `docker compose up -d api1 api2 worker`. Start a **new** `advanced/scenario-J` investigation using **Dataset default** and leave the cutoff blank. This walkthrough uses the fixture counters and runs without a model key.

```dotenv
MERCHANT_SLO_POLICIES='{"payments-api":{"M-1007":{"objective":0.99,"min_eligible":10,"min_coverage":0.8}}}'
```

The service records 4 failures in 13,080 eligible payments and finishes at `NO_INCIDENT`. The independently instrumented M-1007 stream records 13 failures in 13 eligible payments over four of five minutes. Follow **Open M-1007 investigation** on the parent to inspect the merchant’s own evidence and request for traces or change evidence. A minimum of 100 eligible payments would mark this cohort `insufficient-evidence` and withhold the child. Each incident keeps the policy in effect when it started.

For a merchant’s view, run `docker compose exec api1 python manage.py create_operator merchant-reader --role merchant --service payments-api --merchant M-1007` and sign in at `/operator` in a separate browser session. This named reader sees the M-1007 investigation, its objective and its payment counters. Diagnostic review and recovery controls remain with the authorized operators.

#### Case K · Distinguish a feature flag from a configuration change

On 5 December 2026, the hosted `gpt-6-luna` Investigator requested rejection counts by flag state and configuration version in both runs with identical initial inputs. With the comparison unavailable, `gpt-6.2-sol` asked for human evidence. With the controlled supplement, Sol cited all four groups and identified change `CHG-005`. Both configuration versions had 0 failures in 25 requests with the flag off and 5 in 25 with it on. The worker admitted the finding to planning. The four provider receipts account for 29,637 input tokens and 2,741 output tokens. [Recorded decisions, checks and provider receipts](evidence/case-k-hosted.json)

For a recorded hosted comparison, use a dedicated, migrated evaluation database with no background worker. From `backend/`, run the following command with a fresh UUID and credentials for the two investigator models.

```sh
python manage.py evaluate_case_k --provider openai --run-id <UUID> --output case-k-hosted.json
```

The command runs the existing investigation worker at a fixed evidence cutoff. It allows one Luna call and one Sol call per incident, disables lesson delivery for both arms, and stops before planning or execution. The JSON contains the decisions submitted by the models, their provider receipts, the worker’s validation results, the four cohort counts when requested, and the hashes of the initial Luna inputs. To export the same trial again, add `--report-only` and keep its UUID and database. The configured Investigator prompt already describes the available cohort check. This exercise measures its application on Case K.

Configure the hosted worker models, leave `AGENT_COHORT_FILE` empty and start `advanced/scenario-K` with **Model-backed investigation** at the default cutoff. If Luna requests the rejection counts by flag and configuration, the base fixture returns `unavailable` for that read. The incident history shows the measurement status and Sol’s subsequent verdict.

For a second run, set `AGENT_COHORT_FILE=/app/examples/case-k-flag-cohorts.json` in `.env`, run `docker compose up -d --build api1 api2 worker`, then open a new investigation with the same settings. For native Django use the absolute path to `backend/examples/case-k-flag-cohorts.json` and restart the processes. The supplied team-created traffic sample has 5 duplicate-key failures in 25 payments with the flag on and 0 in 25 with it off, under each configuration version. The same targeted read can now return four cited groups. Changing the file leaves the first run’s frozen evidence intact. [Controlled supplement](backend/examples/case-k-flag-cohorts.json)

To exercise Case R, select `agentic/scenario-R` in the same workspace. The worker saves the fault inputs, records each guard result, and escalates when the same plan recurs for the third time in the sequence. The replay creates no recovery effect. The global kill switch and incident takeover forms require a named SRE and a reason. They pause new work and preserve the history of already admitted work.

### Run the controlled Case A recovery

1. Set `CONTROLLED_RECOVERY_ROOT=/var/lib/cha-bagan-recovery` in the Compose `.env` and start the controller alongside the existing stack. Create a named platform engineer account in addition to the SRE who can resolve escalations and acknowledge recovery at H3.

   ```sh
   docker compose --profile controlled-recovery up -d --build
   docker compose exec api1 python manage.py create_operator morgan --role platform
   ```

   On a native installation, set `CONTROLLED_RECOVERY_ROOT` to the same absolute local directory for Django, the worker and the controller. Run `python manage.py migrate` and start `python manage.py run_recovery_controller` alongside `python manage.py run_worker`. The target uses the `git` executable on `PATH`.

2. Obtain a validated finding and Planner proposal in the Django operator workspace using **Dataset default** on the default 02:05 snapshot of `corrected/scenario-A`. This recovery path requires the hosted worker credentials. As the platform engineer, open the saved proposal and select **Open recovery PR**. The worker opens a pull request in an isolated local Git repository and replays identical synthetic traffic against the base and head. At H2, inspect the predicted change in failures, the diff and both Git revisions, then approve that exact version. [Django operator workspace](http://localhost:8080/operator)

3. The worker validates the parent, file scope and manifest changes for the approved Git revisions. It merges conditionally and waits for the independent controller to record the applied revision. The controller counts outcomes on synthetic payment bursts against the loaded connection pool limits. The workspace displays the difference between a Git merge and a recorded application.

4. After five consecutive covered one-minute windows at the original payment objective, sign in as the on-call SRE. Acknowledge the measured verdict and close at H3. The closure records the SRE, applied revision, healthy hold and observed-window budget. The historical 4,260/30,000 counts come from the Case A fixture. The post-change counts come from the controlled synthetic workload.

`backend/tests/integration/test_controlled_recovery.py` drives these same sessions, worker and controller commands against PostgreSQL and an isolated local Git repository. It advances test time through the hold and checks that a missing sample breaks the streak and a changed base invalidates H2.

To exercise a failed first recovery, set `CONTROLLED_VERIFICATION_MERCHANT=M-1007` and `CONTROLLED_PROBE_RETRY_STORM=true` before step 1 and start a fresh incident. Use the default controlled objective of 0.999 for this drill by leaving `MERCHANT_SLO_POLICIES` empty. After the ledger fix, one failed payment among 1,000 meets the service objective. That same failure among 100 M-1007 payments breaches the merchant objective. The verifier reopens the incident with the post-change counts and applied revision, blocks the ineffective action, and queues Luna again. A distinct supported plan needs a fresh H2 approval and a healthy hold across both scopes.

### Changing the SLO

Edit `backend/config/slo.yaml` (objective, exclusion rules, ladder tiers, `tier_comparison`, `long_window_history`) and reload the page. The stored telemetry is evaluated against the updated valid policy. An invalid edit leaves the last loaded policy in use and reports the rejection on `/status`. The file is mounted into the containers.

`backend/config/ports.yaml` chooses the adapter behind each port. After changing it, run `docker compose restart api1 api2 worker`.

Stop with `docker compose down`. Add `-v` to delete the database volume as well.

### Tests

Inside the container, with the stack running:

```bash
docker compose run --rm --no-deps api1 pytest -q
```

From the host (Python 3.12), against the PostgreSQL started by compose. The settings read the same `.env` file at the repository root, so no extra variables are needed.

```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt    # .venv/bin/pip on Linux and macOS
.venv/Scripts/python -m pytest -q
```

Add `-m "not slow"` to skip the test that regenerates the fixtures with another seed.

The architecture test (`backend/tests/architecture/`) fails if anything under `backend/core/` imports a framework, a driver or an adapter, or uses a dynamic import.

### Killing an instance

```bash
docker compose kill api1      # requests through :8080 keep succeeding on api2
docker compose start api1     # back in rotation after two passed checks, about 4 s
docker compose stop worker    # /readyz stays ready and lists "worker" under degraded
```

For the R17 check with Chromium, two Django replicas, native PostgreSQL and HAProxy, use the [native failover runner](docs/r17-failover.md). It checks that the signed-in browser retains its session, the survivor returns the original command receipt, and concurrent duplicate reviews create a single event. The [Compose failover runner](docs/failover.md) also exercises worker and database interruptions. The [Phase 3 verification record](docs/phase-3-verification.md) describes prior runs and their coverage.

### Deployment scope

The supplied Compose configuration is for a local or isolated judge environment with synthetic payments. It publishes diagnostic ports and uses one HAProxy instance and one PostgreSQL instance. Public operation requires TLS, secure session and CSRF cookies, restricted hosts and origins, and private database, API replica, admin and telemetry ports. The controlled Case A executor writes local Git refs in its own target. General production GitOps, multi-host failover and restoration still require deployment-specific verification.

## Assumptions and readings

These are choices the challenge statement leaves open. Each is a configuration value where that is possible.

| Topic | What the platform does |
|---|---|
| Time | Decisions use the dataset's time: its declared decision time when it has one, otherwise the end of its window. The platform clock is only compared with it. If they are more than `clock.max_skew_seconds` apart (300 s), the platform refuses to decide with `time_bases_differ` and allows no automatic action. The default clock is the replay clock; the wall clock is for live telemetry. |
| Indicator | Measured on request observations at the edge. A request is excluded when any enabled rule matches it. Each rule shows the requests it removed and the error rate with that rule alone switched off. |
| Services | Service names come from the directory in the dataset. Every service on the edge path gets an SLO: `edge_defaults` in `slo.yaml`, unless it has its own entry. The request observations name one service; an edge-path service that no observation names is reported as `no_edge_observations` with an empty indicator, and nothing is estimated for it. Services off the edge path have no user-facing objective and are reported on their internal metrics only. |
| Retries | Attempts after the first are excluded, so a request that failed three times counts as one failed request. The rows carry no request id, so a failed first attempt whose retry succeeded would still count as failed. |
| Identical rows | Many requests share a second and can be identical in every column. They are all counted; nothing is de-duplicated by content. |
| Burn rate | Error rate divided by (1 − objective), held as exact fractions, so a value sitting exactly on a tier factor compares the same way everywhere. |
| Tier comparison | A tier fires when its long and its short window are both `>=` the factor (`tier_comparison`). Each tier is judged on its own, so tiers can fire without their neighbours. |
| Page or ticket | The availability ladder pages when the 1-hour and 5-minute pair reaches 14.4× or the 6-hour and 30-minute pair reaches 6×. Tiers 3 and 4 record tickets. Each pair is evaluated using its own time windows and coverage. A firing paging tier can make an incident SEV-1. |
| Severity | SEV-1 only when a paging tier fires. SEV-2 when a ticket tier fires, when part of the fleet is down (one crashed replica) or when a canary is failing, even with no budget burn. SEV-3 for failures with none of these. Log volume plays no part. "Unattributed" is a separate flag. |
| Attribution | Signal, then mechanism, then field, then change (`backend/config/mechanisms.yaml`). A change is a candidate only when its field can produce a mechanism the telemetry shows; being recent is never enough. An older revision of the same field is ruled out as superseded. A retry policy is an amplifier and is never named as the cause. With no mechanism signal the result is `UNATTRIBUTED` with the gaps and one question. |
| Confidence | A class backed by the kinds of evidence: `established` (metric, log and trace), `probable` (two), `possible` (one), `unknown`. No percentages anywhere. |
| Retry amplification | Three separate numbers, each with its counters: failed-attempt rate, attempts per failed request, load amplification. The rows have no request id, so retries are taken to belong to requests whose first attempt failed. |
| Earlier remediation | An action by the platform found in the telemetry is compared before and after. If the error rate did not fall, the action is not repeated and the previous value is marked an invalid rollback target. |
| Long windows | The Part I files cover five minutes, far less than the 1 h to 3 d windows. With `long_window_history: observed` (the default) the rate of the telemetry that exists stands for the whole window. With `clean_prior` the unseen part is taken as error-free at the same traffic, which divides a five-minute burn by 12 for the one-hour window (142× becomes 11.8×). Both figures and the coverage are always shown. |
| Objective of 100% | There is no error budget, so the burn rate is reported as undefined (`no_budget`) and no tier fires. The failed-request count is still shown. |
| Empty window | With no valid requests the error rate and burn are undefined (`no_requests`) and every tier reads `no_data`. Nothing is divided by zero. |
| Answer hints in the fixtures | The fixture index and the commentary keys inside each file are never read by decision code. Datasets are found by listing the directory; the commentary keys are dropped where the file is read. Tests enforce both. |
| Two fixture sets | `original/…` is the statement as written, `corrected/…` its Section 17 reading. Both are served; neither is preferred in code. |

## Layout

| Path | Content |
|---|---|
| `frontend/` | Main Next.js console and mock API for local development |
| `apps/web/` | Standalone read-only fixture console and its local acceptance harness |
| `backend/` | Django API, worker, domain core, fixtures and tests (paths below are inside it) |
| `core/` | Domain records and port interfaces. Standard library only |
| `adapters/` | Implementations of the ports (clock, event store, fixture telemetry, rules and fault reasoning, configuration) |
| `entrypoints/` | The HTTP API and the worker process |
| `config/` | Django settings, `ports.yaml` (which adapter each port uses), `slo.yaml` (the SLO policy) and the composition root |
| `deploy/` | HAProxy, telemetry pipeline and monitoring configuration |
| `fixtures/`, `tools/` | Challenge fixtures and their scripts |
| `tests/` | Architecture, unit, integration and acceptance-case files |
| `docs/` | API contract, architecture background and verification runbooks |

## Fixtures and attribution

The telemetry fixtures and three scripts come unchanged from the official challenge repository, https://github.com/LotifurShabbir/pset_final:

| Path here | Path in the official repository |
|---|---|
| `fixtures/` | `fixtures/` |
| `tools/make_fixtures.py` | `tools/make_fixtures.py` |
| `tools/check_fixtures.py` | `tools/check_fixtures.py` |
| `tools/check_cases.py` | `tests/check_cases.py` |
| `tests/acceptance/cases-part1.json`, `cases-part2.json` | `tests/acceptance/` |

Check them, or regenerate with another seed (Python 3.10+, standard library only):

```bash
cd backend
python tools/check_fixtures.py
python tools/check_cases.py
python tools/make_fixtures.py --seed 7 --out var/fixtures-seed7
```
