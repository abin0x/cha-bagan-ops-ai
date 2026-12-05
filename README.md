# CHA-BAGAN OPS AI

An incident commander for a service mesh: it decides whether an SLO is really burning, attributes the failure to a specific configuration change, proposes a safe recovery action, and waits for a human when one owns the outcome.

Built for the AI Builders Hackathon 2026 Grand Finale (challenge "CHA-BAGAN OPS AI").

The Investigator and Recovery Planner run as Django worker jobs. Luna investigates first. A grounded finding goes directly to the Sol Recovery Planner. If Luna is stuck, the Sol Investigator gets one higher-context attempt. If it also fails to establish a cause, a named operator can help. The Django operator workspace can also run an opt-in controlled Git recovery for corrected Case A.

Advanced fixtures I–Q and the ten variants support saved rules-based investigations and checked proposals after named review. Case R uses the same PostgreSQL-backed worker to replay model failures and record which guardrails held or escalated. The release includes lifecycle transition checks, shared command receipts, live fixture reloading, and optional local telemetry and platform monitoring.

| Entry point | What to use it for |
| --- | --- |
| [Indicator and dataset API](http://localhost:8080/) | Inspect payment SLOs and diagnoses without signing in. |
| [Django operator workspace](http://localhost:8080/operator) | Named sign-in, investigation and review, stop and takeover controls, and the opt-in Case A recovery through H3. |
| [Main Next.js console](frontend/README.md) | In Django mode, view the overview, incidents, SLOs, diagnosis, observations, revisions, services, audit trail and platform health. Incident commands use the signed-in operator’s Django session. The development walkthrough uses mock data. |
| [Read-only fixture console](apps/web/README.md) | Run the standalone incident and recovery comparison at `/incidents?mode=fixture` with its bundled sample projections. |
| [Payments simulator](simulator/README.md) | Generate synthetic payment traffic and incidents for the live telemetry profile. |

PostgreSQL stores versioned procedures, full-text documents and 384-dimensional pgvector embeddings. Both roles can retrieve approved lessons. Compose starts in shadow mode so operators can examine retrieval before enabling guidance. [Lesson retrieval and promotion](docs/lesson-retrieval.md)

See the [API contract](docs/api.md) for current route coverage and the [architecture notes](docs/architecture/README.md) for the running topology and design background.
The [C4 diagrams](docs/architecture/c4.md), [architecture decisions](docs/adr/), [lifecycle](docs/architecture/lifecycle.md), and [diagnosis safety chain](docs/safety-chain.md) describe the integration boundaries.

## Judge walkthrough and evidence

The [three-minute demo](docs/demo.md) follows a payment incident from its measured impact to a verified recovery and opens the recorded agent decisions.

| Recorded check | Result |
| --- | --- |
| [Paired hosted Case K runs](docs/evidence/case-k-hosted.json) | At `03b7bcd`, the two investigations started with identical inputs. Sol requested help when the comparison was missing and cited all four measured groups when supplied. |
| [Two fresh synthetic incidents](docs/evidence/hosted-generated/scorecard.json) | At `6c55586`, Luna identified a supported change in one incident. In the other, the selected trace lookup left the cause uncertain and Sol asked a human for downstream evidence. The [three hosted responses](docs/evidence/hosted-generated/hosted-decisions.json) used 7,876 tokens in total. These checks stop at the investigation handoff. |
| [Replica interruption](docs/evidence/instance-kill.md) and [worker alert](docs/evidence/alert-drill.md) | The recorded drills cover command replay across API replicas and alert delivery when the worker stalls and recovers. |
| [Freeze candidate failover drill](docs/evidence/freeze-native-failover.json) | On the integrated backend at `7df87d1`, a Chromium operator session survived a Django replica failure behind native HAProxy. The other replica replayed the command with one recorded review. HAProxy marked the failed replica down in 7.813 seconds. |

## Setup from a clean clone

The core stack needs Git and Docker Desktop or Docker Engine with the Compose plugin. The two Next.js consoles run separately and use the Node versions documented below.

1. Clone the hackathon freeze branch and record the commit you are running.

   ```bash
   git clone --branch codex/final-freeze https://github.com/abin0x/cha-bagan-ops-ai.git
   cd cha-bagan-ops-ai
   git rev-parse HEAD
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
| `GET /status` | Selected adapters, configuration file status and the worker’s last heartbeat |

### Run a console

Run the main console with Node 22 (`>=22.12 <23`). The default development run starts a mock API with demo roles and data.

```sh
cd frontend
npm ci
npm run dev
```

For Django-backed reads and signed-in incident commands, start the core stack and run `npm run dev:web` from `frontend/` with `CHABAGAN_API_MODE=django`, `CHABAGAN_API_ORIGIN=http://localhost:8080`, and `CHABAGAN_BACKEND_ORIGIN=http://localhost:8080`. Use the same environment for `npm run build` and `npm run start` since browser rewrites are resolved at build time. Django's `CSRF_TRUSTED_ORIGINS` must include the console origin. The local defaults cover `localhost:3000` and `127.0.0.1:3000`. The Django `/operator` workspace also exposes the detailed agent and lesson history.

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
4. Confirm a supported finding or record a cited correction or decline. The named review stays in the incident history. Acceptance queues a deterministic Planner job, which records the checked proposal. The controlled Git target accepts hosted corrected Case A only.

The five-minute impact uses complete adjacent counter samples. The supplied series end one sample before the exclusive window end, so the final snapshot typically covers four of the five minutes. The longer diagnosis evaluates the recorded history separately. Use the PostgreSQL-backed `tests/integration/test_investigator_handoff.py` suite to exercise the saved path for all nine cases and ten variants.

#### Case J · A healthy service with a failing merchant

Set the following entry in the repository's `.env`, then run `docker compose up -d api1 api2 worker`. Start a **new** `advanced/scenario-J` investigation using **Dataset default** and leave the cutoff blank. This walkthrough uses the fixture counters and runs without a model key.

```dotenv
MERCHANT_SLO_POLICIES='{"payments-api":{"M-1007":{"objective":0.99,"min_eligible":10,"min_coverage":0.8}}}'
```

The service records 4 failures in 13,080 eligible payments and finishes at `NO_INCIDENT`. The independently instrumented M-1007 stream records 13 failures in 13 eligible payments over four of five minutes. Follow **Open M-1007 investigation** on the parent to inspect the merchant’s own evidence and request for traces or change evidence. A minimum of 100 eligible payments would mark this cohort `insufficient-evidence` and withhold the child. Each incident keeps the policy in effect when it started.

For a merchant’s view, run `docker compose exec api1 python manage.py create_operator merchant-reader --role merchant --service payments-api --merchant M-1007` and sign in at `/operator` in a separate browser session. This named reader sees the M-1007 investigation, its objective and its payment counters. Diagnostic review and recovery controls remain with the authorized operators.

#### Case K · Distinguish a feature flag from a configuration change

On 5 December 2026, the hosted `gpt-6-luna` Investigator requested rejection counts by flag state and configuration version in both runs with identical initial inputs. With the comparison unavailable, `gpt-6.2-sol` asked for human evidence. With the controlled supplement, Sol cited all four groups and identified change `CHG-005`. Both configuration versions had 0 failures in 25 requests with the flag off and 5 in 25 with it on. The worker admitted the finding to planning. The four provider receipts account for 29,637 input tokens and 2,741 output tokens. [Recorded decisions, checks and provider receipts](docs/evidence/case-k-hosted.json)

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

2. Obtain a validated finding and Planner proposal in the Django operator workspace using **Dataset default** on the default 02:05 snapshot of `corrected/scenario-A`. This recovery path requires the hosted worker credentials. As the platform engineer, inspect the current holds on the saved proposal. Select each hold you can acknowledge, then choose **Open recovery PR** in Django or **Release to Git** in the Next.js console. The release records the named acknowledgments and evaluates the safety chain. H2 evaluates it again at approval. New holds and refusals block the merge. The worker opens a pull request in an isolated local Git repository and replays identical synthetic traffic against the base and head. At H2, inspect the predicted change in failures, the diff and both Git revisions, then approve that exact version. [Django operator workspace](http://localhost:8080/operator)

3. The worker validates the parent, file scope and manifest changes for the approved Git revisions. It merges conditionally and waits for the independent controller to record the applied revision. The controller counts outcomes on synthetic payment bursts against the loaded connection pool limits. The workspace displays the difference between a Git merge and a recorded application.

4. After five consecutive covered one-minute windows at the original payment objective, sign in as the on-call SRE. Acknowledge the measured verdict and close at H3. The closure records the SRE, applied revision, healthy hold and observed-window budget. The historical 4,260/30,000 counts come from the Case A fixture. The post-change counts come from the controlled synthetic workload.

`backend/tests/integration/test_controlled_recovery.py` drives these same sessions, worker and controller commands against PostgreSQL and an isolated local Git repository. It advances test time through the hold and checks that a missing sample breaks the streak and a changed base invalidates H2.

To exercise a failed first recovery, set `CONTROLLED_VERIFICATION_MERCHANT=M-1007` and `CONTROLLED_PROBE_RETRY_STORM=true` before step 1 and start a fresh incident. Use the default controlled objective of 0.999 for this drill by leaving `MERCHANT_SLO_POLICIES` empty. After the ledger fix, one failed payment among 1,000 meets the service objective. That same failure among 100 M-1007 payments breaches the merchant objective. The verifier reopens the incident with the post-change counts and applied revision, blocks the ineffective action, and queues Luna again. A distinct supported plan needs a fresh H2 approval and a healthy hold across both scopes.

### Changing configuration and fixtures

Edit `backend/config/slo.yaml` (objective, exclusion rules, ladder tiers, `tier_comparison`, `long_window_history`) and reload the page. The stored telemetry is evaluated against the updated valid policy. An invalid edit leaves the last loaded policy in use and reports the rejection on `/status`. The file is mounted into the containers.

`backend/config/safety.yaml` configures the ordered diagnosis safety chain and also reloads at runtime. Controlled release and H2 merge approval both re-evaluate the safety chain in addition to checking authority and the exact revision.

`backend/config/ports.yaml` chooses the adapter behind each port. After changing it, run `docker compose restart api1 api2 worker`.

The backend checks its read-only fixture mount for additions, changes and removals. Copy a complete file into its dataset directory. Request fixtures end in `.compact.json` and time-series fixtures in `.json`. New requests see the refreshed fixture. Admitted incidents retain their saved evidence.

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

The service-level alert route reports a page or ticket decision. Operator notifications from the optional Prometheus overlay go to its configured receiver. Only hosted corrected Case A supports the opt-in Git executor. The scenario R fault replay and scripted walkthrough terminate before an external effect.

The supplied Compose configuration is for a local or isolated judge environment with synthetic payments. It publishes diagnostic ports and uses one HAProxy instance and one PostgreSQL instance. Public operation requires TLS, secure session and CSRF cookies, restricted hosts and origins, and private database, API replica, admin and telemetry ports. The controlled Case A executor writes local Git refs in its own target. General production GitOps, multi-host failover and restoration still require deployment-specific verification.

## Assumptions and readings

These are choices the challenge statement leaves open, or readings of a point where it contradicts itself. Each line names the file where the choice is set. The configuration files are in `backend/config/`.

| Topic | What the platform does | Where it is set |
|---|---|---|
| Tier actions | Our reading: only tier 1 (1 hour and 5 minutes, factor 14.4) has the action `page`. Tiers 2 (6 hours and 30 minutes, factor 6), 3 (1 day and 2 hours, factor 3) and 4 (3 days and 6 hours, factor 1) have the action `ticket`: a recorded, visible decision at every tier, with nobody paged. The reason is the statement's own examples. Acceptance case B expects "burn rate below the page threshold" at a burn of 7, and the 99% example (scenario A at 14.2, just under 14.4) is meant to stop paging; with tier 2 as `page` both would page. So `original/scenario-B` (burn 6.98, tiers 2 to 4) and scenario A at 99% open a ticket and are `SEV-2`, and scenario A at 99.9% pages through tier 1 and is `SEV-1`. Making tier 2 page again is one line in `slo.yaml`. | `burn_rate_ladder[].action` in `slo.yaml` |
| The `>=` comparison | A tier fires when its long and its short window are both greater than or equal to the factor. Each tier is judged on its own, so tiers can fire without their neighbours (`advanced/scenario-M` fires tiers 1, 2 and 4). | `tier_comparison` in `slo.yaml` |
| Long-window history | The request-level datasets cover five minutes, far less than the windows of one hour to three days. With `observed`, the shipped value, the rate of the telemetry that exists stands for the whole window. With `clean_prior` the unseen part counts as error-free, which turns 142 into 11.83 for the one-hour window. Both readings and the coverage are always shown ([ADR 0004](docs/adr/0004-decision-time-from-telemetry.md)). | `long_window_history` in `slo.yaml` |
| The 30-minute boundary | A human change is recent when its age is less than 30 minutes at the dataset's decision time. The age runs from the sync time when one is recorded, otherwise from the commit time. A change exactly 30 minutes old is not recent. | `human_recency.window` and `human_recency.at_exactly_window` in `safety.yaml` |
| Who counts as human | An author who matches none of the listed bot patterns and is not one of the platform's own identities is a human. When automation wrote a commit and a person merged it, the person who merged answers for it. | `principals` in `safety.yaml`; `settings.platform_identities` in `mechanisms.yaml` |
| Scenario B, two readings | The statement calls 0.7% "inside the objective", although it is a burn of 7. Both readings are served. `original/scenario-B`: 181 of 25,920 failed, 0.698%, burn 6.98; tiers 2 to 4 fire, all ticket tiers, so nothing pages. `corrected/scenario-B`: 18 of 25,758, 0.07%, burn 0.7; no tier fires, and the incident is `SEV-2` because a canary is failing. | `backend/fixtures/scenario-B.compact.json` and `backend/fixtures/corrected/scenario-B.compact.json` |
| Original and corrected datasets | `original/...` is the statement as first written. `corrected/...` follows the corrections the statement itself lists in its Section 17. Both are served and neither is preferred in code. The files directly under `backend/fixtures/` are the `original` set. | `backend/adapters/fixtures/part1.py` |
| Four distinct 409 cases | The statement speaks of three conflict rows and lists four. Each has its own code. Wrong status is `invalid-transition` and closure without a verified recovery is `verification-missing`. The release returns `recent-human-change` when a recent human change is not acknowledged (with its siblings `emergency-change` and `ownership-not-established` for the other holds a person may clear) and `approval-missing` when the releasing role is not one of the action's approval roles. A chain refusal is answered with its own code (`controller-conflict`, `blast-radius`, `already-applied`, `invalid-rollback-target`), as are a sync window (`sync-window`) and the autonomy level (`autonomy-level`). Each such 409 carries `reasons`, `holds` and `clearable_holds`. The command routes also return `stale-revision`, `idempotency-conflict`, `automation-paused`, `recovery-disabled`, `target-out-of-scope` and `ambiguous-receipt` with status 409. | `backend/adapters/persistence/handoff.py`, `recovery.py` and `safety_gate.py`; `ERROR_CODES` in `backend/core/safety/chain.py` |
| Acknowledged holds on a release | The release stays one command. When guard 1 (recent human change), guard 2 (emergency) or the "not established" hold of guard 3 holds at the moment of the command, the release must name each of them in `acknowledged_holds`, from a role listed in that guard's `cleared_by`; the release itself is the approval of guard 8. Without the field the answer is 409 with the deciding guard's code. A list that differs from the holds active now is 409 `stale-revision` with the current holds; a role not allowed to clear a named hold is 403. A refused release appends `controlled_release_refused` to the incident and is not kept under its idempotency key, so the same key can be sent again with the acknowledgement and applies exactly once. The accepted release event records the eight guard results, which holds were cleared, by whom and in which role. Refusals, sync windows, the autonomy level and the kill switch are never cleared this way. | `backend/adapters/persistence/safety_gate.py`; `cleared_by` in `safety.yaml` |
| Decision time | Decisions use the dataset's time: its declared decision time when it has one, otherwise the end of its window. The platform clock is only compared with it. More than `max_skew_seconds` (300) apart, the platform refuses to decide with `time_bases_differ`. | `clock` in `ports.yaml`; `backend/core/decision/time_base.py` |
| Indicator and exclusions | Measured on request observations at the edge. A request is excluded when any enabled rule matches it: canary traffic, requests the mesh rejected locally, and attempts after the first. Each rule shows what it removed and the error rate with that rule alone switched off. | `exclusions` in `slo.yaml` |
| Retries | Attempts after the first are excluded, so a request that failed three times counts once. The rows carry no request id, so a failed first attempt whose retry succeeded still counts as failed. | `exclusions` (`retried-attempt`) in `slo.yaml` |
| Identical rows | Many requests share a second and can be identical in every column. All are counted; nothing is de-duplicated by content. | `backend/core/slo/engine.py` |
| Services | Service names come from the directory inside the dataset. Every service on the edge path gets the default SLO unless it has its own entry. A service that no request observation names is reported as `no_edge_observations`, and nothing is estimated for it. | `edge_defaults` and `services` in `slo.yaml` |
| Burn rate | Error rate divided by (1 − objective), held as exact fractions, so a value exactly on a tier factor compares the same way everywhere. | `backend/core/slo/engine.py` |
| Objective of 100% | There is no error budget, so the burn is reported as undefined (`no_budget`) and no tier fires. | `backend/core/slo/engine.py` |
| Empty window | With no valid requests the error rate and the burn are undefined (`no_requests`) and every tier reads `no_data`. | `backend/core/slo/engine.py` |
| Remaining error budget | The datasets cover minutes of a 30-day window. What the covered minutes spent is measured: the burn rate times the covered share of the window (142 × 5 minutes / 30 days = 1.644% for corrected A at 99.9%; 0.164% at 99%). What was spent earlier in the month cannot be read from the telemetry, so it is declared, 0 in the shipped file, and the report says it is declared. The remaining budget is 1 minus both. The time left assumes the current burn continues. | `opening_budget_spent` and `window_days` in `slo.yaml`; `backend/core/slo/budget.py` |
| Affected set | Built from the same request rows and exclusions as the indicator, one entry per service and route, so the counts add up to the indicator. A route is affected when its user-visible error rate is above the rate the objective allows (0.1% at 99.9%); a few failures inside the objective are counted and shown, and affect nothing. Failures an exclusion removed, such as a failing canary, are shown beside each route and never count toward it. A service is never added because it shares a namespace, a team or a dependency. The rows carry no user or session id, so the number of users is reported as unknown, with the failed request count as its upper bound. Time-series datasets have no per-request route and show no route list. | `backend/core/slo/impact.py` |
| Latency | A request is slow above 300 ms. The latency objective is 99%, with a single tier that records a ticket. | `latency` in `slo.yaml` |
| Severity | `SEV-1` only when a paging tier fires. `SEV-2` when a ticket tier or the latency tier fires, when one replica is down or when a canary is failing. `SEV-3` when a failure mechanism is visible and none of these holds. A tier in the reasons names its threshold, for example `paging tier firing: tier 1 (threshold 14.4×)`. Log volume plays no part, and "unattributed" is a separate flag. | `severity.rules` in `mechanisms.yaml` |
| Attribution | Signal, then mechanism, then field, then change. A change is a candidate only when its field can produce a mechanism the telemetry shows and its object belongs to the failing upstream; being recent is never enough. A retry policy is an amplifier and is never named as the cause. | `mechanisms` and `settings` in `mechanisms.yaml` |
| Confidence | A class backed by the kinds of evidence: `established`, `probable`, `possible`, `unknown`. No percentages anywhere. | `backend/core/attribution/engine.py` |
| Retry amplification | Three separate numbers, each with its counters: failed-attempt rate, attempts per failed request, load amplification. | `backend/core/slo/amplification.py` |
| Earlier remediation | An action by the platform that is found in the telemetry is compared before and after. If the error rate did not fall, the action is not repeated and its value is an invalid rollback target. | `settings.platform_identities` in `mechanisms.yaml`; `backend/core/safety/target.py` |
| Text that reads like an instruction | Log lines, change messages and span attributes are matched against a pattern list. A match is flagged and quoted, and changes nothing in the diagnosis. | `injection_patterns` in `mechanisms.yaml` |
| Safety chain | A rollback-target check, then eight guards in a fixed order. All eight are recorded; the first that does not pass decides. A hold leads to `AWAITING_APPROVAL`, a refusal to `ESCALATED`. A guard that lacks a fact holds with "not established". The holds of a recent human change, an emergency change and an owner not established end only when the person releasing the action names each one (`acknowledged_holds`) and holds a role allowed to clear it; a sync window, the autonomy level, the kill switch and every refusal are never cleared that way. | `order` and `cleared_by` in `safety.yaml` |
| Autonomy | Reverting through a pull request needs level L1 and an approval; a direct rollback needs L2. The shipped level is L1, and the kill switch puts every action at L0. | `autonomy` and `actions` in `safety.yaml` |
| Lifecycle | Ten statuses. The running flow keeps sixteen finer states, each mapped to one status. An investigation that finds no incident has no status. | `backend/core/lifecycle/table.py` and `phases.py` |
| Readiness | `/readyz` fails only when the database is unreachable. A stopped worker or a rejected configuration file is listed under `degraded` and the instance stays in rotation. | `backend/entrypoints/api/health.py` |
| Answer hints in the fixtures | The fixture index and the commentary keys inside each file are never read by decision code. Datasets are found by listing the directory. | `backend/adapters/fixtures/part1.py` |
| Datasets that change | The fixture directory is listed, and each file checked for a change, at most once a second. A file that cannot be parsed is refused with `503 dataset-unreadable`; its earlier content is never served in its place. | `metrics_query.recheck_seconds` in `ports.yaml` |

## Layout

| Path | Content |
|---|---|
| `frontend/` | Main Next.js console with Django and mock API modes |
| `apps/web/` | Standalone read-only fixture console and its local acceptance harness |
| `backend/` | Django API, worker, domain core, fixtures and tests (paths below are inside it) |
| `core/` | Domain records and port interfaces. Standard library only |
| `adapters/` | Implementations of the ports (clock, event store, fixture telemetry, rules and fault reasoning, configuration) |
| `entrypoints/` | The HTTP API and the worker process |
| `config/` | Django settings, `ports.yaml` (which adapter each port uses), `slo.yaml` (the SLO policy) and the composition root |
| `deploy/` | HAProxy, telemetry pipeline and monitoring configuration |
| `simulator/` | Synthetic payments, fault drills and live signal generation |
| `fixtures/`, `tools/` | Challenge fixtures and their scripts |
| `tests/` | Architecture, unit, integration and acceptance-case files |
| `docs/` | API contract, architecture background and verification runbooks |

## Fixtures and attribution

The telemetry fixtures and three scripts come unchanged from the official challenge repository, https://github.com/LotifurShabbir/pset_final:

| Path here | Path in the official repository |
|---|---|
| `backend/fixtures/` | `fixtures/` |
| `backend/tools/make_fixtures.py` | `tools/make_fixtures.py` |
| `backend/tools/check_fixtures.py` | `tools/check_fixtures.py` |
| `backend/tools/check_cases.py` | `tests/check_cases.py` |
| `backend/tests/acceptance/cases-part1.json`, `cases-part2.json` | `tests/acceptance/` |

Check them, or regenerate with another seed into a separate directory (Python 3.10+, standard library only):

```bash
cd backend
python tools/check_fixtures.py
python tools/check_cases.py
python tools/make_fixtures.py --seed 7 --out var/fixtures-seed7
```
