# CHA-BAGAN OPS AI

An incident commander for a service mesh: it decides whether an SLO is really burning, attributes the failure to a specific configuration change, proposes a safe recovery action, and waits for a human when one owns the outcome.

Built for the AI Builders Hackathon 2026 Grand Finale (challenge "CHA-BAGAN OPS AI").

The Investigator and Recovery Planner run as Django worker jobs. An on-call SRE or scoped service owner reviews the cited finding before the Planner can draft a recovery proposal. The Django operator workspace can also run an opt-in controlled Git recovery for corrected Case A.

Advanced fixtures I–Q and the ten variants also support saved investigations. They use the local attribution rules and the same PostgreSQL-backed operator and worker workflow.

## Setup from a clean clone

You need Git and Docker Desktop (or Docker Engine with the Compose plugin). Nothing else has to be installed to run the platform.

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
   | `OPENAI_API_KEY`, `OPENAI_MODEL` | For hosted investigations, supply a project key and a model available to that project that supports Responses structured outputs. Compose passes both to the worker. You can run the SLO dashboard and offline tests with placeholders. |
   | `OPENAI_SERVICE_TIER` | The example requests `fast` for both agents. Leave it blank to use the OpenAI project's default tier. |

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
| http://localhost:8080 | Operator entry point (HAProxy in front of both API instances) |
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

### Run the corrected A handoff

1. Start the stack with the worker credentials configured. Create a named operator in an interactive terminal. The command prompts for a password.

   ```sh
   docker compose exec api1 python manage.py create_operator alice --role sre
   ```

   To give a separate reviewer access to payment incidents, create their account with `--role owner --service payments-api`. For a native installation run `python manage.py migrate` in `backend/`, create the account there, and start `python manage.py run_worker`. The worker reads its OpenAI settings from the project's ignored `.env`. Values set in the worker process environment take precedence. Restart the native worker after editing the file, or run `docker compose up -d --build worker` with Compose.

   The example selects `gpt-6.2-sol` with `OPENAI_SERVICE_TIER=fast` for the Investigator and the Recovery Planner. Fast costs twice the Standard rate for the same context length. The incident JSON records the requested tier and, when OpenAI reports it, the tier that served each response. [OpenAI model pricing](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [Fast mode guide](https://developers.openai.com/api/docs/guides/fast-mode)

2. Open [the Django operator workspace](http://localhost:8080/operator), sign in as the SRE and start `corrected/scenario-A`. The default cutoff is 02:05 Bangladesh time and the covered five-minute window contains 4,260 failures in 30,000 eligible payments. An earlier cutoff creates a separate snapshot. At 02:01 the Investigator cannot cite totals that first become available at 02:05.

3. Open the finding and inspect its citations, owner and alternative explanation. At H1 the named SRE or scoped owner can confirm it, supply a supported correction, or decline with a reason. Acceptance saves the reviewed revision and queues the Planner in one transaction. The covered 14.2% failure rate keeps the job at P1. Refreshing the incident reopens the stored proposal, including its target, field values, expected payment signal, verification and contingency.

The same workspace opens from the Next.js Agent page when local ingress is enabled. Set `CHABAGAN_BACKEND_ORIGIN` before starting Next.js if Django uses another address. Add the Next.js origin to Django's `CSRF_TRUSTED_ORIGINS` when proxying from another origin. Check `worker.openai_configuration` on `/status` to see whether a recent worker heartbeat reported a key and model. The incident records the result of each model attempt.

The handoff integration test uses PostgreSQL and simulated OpenAI HTTP responses. The paid acceptance tests use the worker's configured OpenAI project and a pytest test database. They check both hosted roles, the early-cutoff evidence request, and the full controlled recovery through H3. On PowerShell, run the following from `backend/`.

```powershell
$env:RUN_LIVE_OPENAI = "1"
python -m pytest -q -m live_openai
Remove-Item Env:RUN_LIVE_OPENAI
```

### Verify the local telemetry pipeline

Run the standalone telemetry project from the repository root with Docker Compose and Python 3.10 or newer.

```sh
docker compose -f docker-compose.telemetry.yml up -d
python tools/telemetry/check.py
```

The check waits for a baseline scrape and submits one synthetic request to the probe on port 18080. It expects a new counter value in Prometheus on port 9090, the matching OTLP log in Loki on port 3100 and the correlated span in Tempo on port 3200. The log and span must resolve to the same probe and trace IDs. Prometheus scrapes the Collector exporter, and the Collector scrapes the workload's `/metrics` endpoint. The workload sends logs and traces to the Collector's OTLP HTTP receiver on port 4318.

This is a local Compose project with loopback host bindings and its own storage volumes. Inspect the services with `docker compose -f docker-compose.telemetry.yml logs` and stop them with `docker compose -f docker-compose.telemetry.yml down`. The check exits nonzero if a required signal is missing.

On Windows, the same check can use the pinned native executables. Extract the Windows AMD64 releases under `backend/var/telemetry-runtime` and run `python tools/telemetry/check_native.py`. The runner starts all four services and the probe on loopback, saves logs under the runtime directory and shuts down its processes when the check finishes. [Collector Contrib 0.128.0](https://github.com/open-telemetry/opentelemetry-collector-releases/releases/tag/v0.128.0) · [Prometheus 3.5.0](https://github.com/prometheus/prometheus/releases/tag/v3.5.0) · [Loki 3.5.12](https://github.com/grafana/loki/releases/tag/v3.5.12) · [Tempo 2.8.2](https://github.com/grafana/tempo/releases/tag/v2.8.2)

### Run an advanced investigation

1. Start PostgreSQL, Django and the worker. Sign in at `/operator` as an on-call SRE using the account setup above.
2. Select an `advanced/` or `variants/` dataset. An optional `as_of` timestamp selects the evidence cutoff. The default is the dataset's final decision time.
3. Open the saved investigation after the worker finishes. Inspect its severity, evidence citations, candidate changes, availability and latency, and any evidence request. For example, J records a measured within-objective result, L identifies a dependency, and P asks for missing change evidence.
4. Confirm a supported finding or record a cited correction or decline. The named review stays in the incident history. This rules workflow stops at investigation and review.

The five-minute impact uses complete adjacent counter samples. The supplied series end one sample before the exclusive window end, so the final snapshot typically covers four of the five minutes. The longer diagnosis evaluates the recorded history separately. Use the PostgreSQL-backed `tests/integration/test_investigator_handoff.py` suite to exercise the saved path for all nine cases and ten variants.

### Run the controlled Case A recovery

1. Set `CONTROLLED_RECOVERY_ROOT=/var/lib/cha-bagan-recovery` in the Compose `.env` and start the controller alongside the existing stack. Create a named platform engineer account in addition to the SRE used for H1 and H3.

   ```sh
   docker compose --profile controlled-recovery up -d --build
   docker compose exec api1 python manage.py create_operator morgan --role platform
   ```

   On a native installation, set `CONTROLLED_RECOVERY_ROOT` to the same absolute local directory for Django, the worker and the controller. Run `python manage.py migrate` and start `python manage.py run_recovery_controller` alongside `python manage.py run_worker`. The target uses the `git` executable on `PATH`.

2. Complete H1 in the [Django operator workspace](http://localhost:8080/operator) on the default 02:05 snapshot of `corrected/scenario-A`. As the platform engineer, open the saved proposal and select **Open recovery PR**. The worker creates an isolated local Git repository for this incident and opens one ref-backed pull request with the reviewed ledger patch. At H2, review the displayed diff, base SHA and head SHA, then approve that exact version.

3. The worker validates the parent, file scope and manifest changes for the approved Git revisions. It merges conditionally and waits for the independent controller to record the applied revision. The controller counts outcomes on synthetic payment bursts against the loaded connection pool limits. The workspace displays the difference between a Git merge and a recorded application.

4. After five consecutive covered one-minute windows at the original payment objective, sign in as the on-call SRE. Acknowledge the measured verdict and close at H3. The closure records the SRE, applied revision, healthy hold and observed-window budget. The historical 4,260/30,000 counts come from the Case A fixture. The post-change counts come from the controlled synthetic workload.

`backend/tests/integration/test_controlled_recovery.py` drives these same sessions, worker and controller commands against PostgreSQL and an isolated local Git repository. It advances test time through the hold and checks that a missing sample breaks the streak and a changed base invalidates H2.

### Changing the SLO

Edit `backend/config/slo.yaml` (objective, exclusion rules, ladder tiers, `tier_comparison`, `long_window_history`) and reload the page. The stored telemetry is evaluated again under the new values; nothing is ingested again, no code changes and no restart is needed. The file is mounted into the containers.

`backend/config/ports.yaml` chooses the adapter behind each port. After changing it, run `docker compose restart api1 api2 worker`.

Stop with `docker compose down`. Add `-v` to delete the database volume as well.

### Memory

The default stack uses about 350 MiB: PostgreSQL 46, each API instance 87, worker 40, HAProxy 74 (measured with `docker stats`).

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
| Page or ticket | Each ladder tier has an `action` in `slo.yaml`. Only tier 1 is `page`; tiers 2 to 4 are `ticket`: a recorded, visible decision that wakes no one. So a 7× burn is below the page threshold but is still recorded, and 14.2× at a 99% objective is a ticket, not a page. Only a page can make an incident SEV-1. |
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
| `frontend/` | Next.js operator console (see `frontend/README.md`) |
| `backend/` | Django API, worker, domain core, fixtures and tests (paths below are inside it) |
| `core/` | Domain records and port interfaces. Standard library only |
| `adapters/` | Implementations of the ports (clock, event store, fixture telemetry, rules and fault reasoning, configuration) |
| `entrypoints/` | The HTTP API and the worker process |
| `config/` | Django settings, `ports.yaml` (which adapter each port uses), `slo.yaml` (the SLO policy) and the composition root |
| `deploy/` | HAProxy configuration |
| `fixtures/`, `tools/` | Challenge fixtures and their scripts |
| `tests/` | Architecture, unit, integration and acceptance-case files |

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
