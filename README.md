# CHA-BAGAN OPS AI

CHA-BAGAN OPS AI is an incident commander for a service mesh. It measures whether a service level objective (SLO) is really burning its error budget, attributes the failure to a specific configuration change or says why it cannot, and assesses a recovery action against an ordered chain of safety guards. A language model may draft a finding and a plan, but named people review the finding, release the plan and close the incident.

It was built for the AI Builders Hackathon 2026 Grand Finale (challenge "CHA-BAGAN OPS AI"). This file describes the code at commit `08c912c` on 5 December 2026.

| Entry point | What to use it for |
| --- | --- |
| [Indicator page](http://localhost:8080/) and JSON API | The SLO report and the diagnosis for every dataset. No sign-in. |
| [Django operator workspace](http://localhost:8080/operator) | Named sign-in, investigation and review, stop and takeover controls, and the opt-in recovery for corrected Case A. |
| [Main Next.js console](frontend/README.md) | Its own mock walkthrough, or, built in Django mode, the overview, incidents, SLO, diagnosis, observations, revisions, services, audit trail and platform health, with the incident commands sent through the operator's Django session. |
| [Read-only fixture console](apps/web/README.md) | A standalone incident and recovery comparison at `/incidents?mode=fixture`, with bundled sample data. It does not talk to this backend. |

## What works, what is partial, what is not built

A *dataset* is one file of recorded telemetry for one scenario of the challenge. The *request-level* datasets (`original/...` and `corrected/...`, scenarios A to H) hold five minutes of single requests. The *time-series* datasets (`advanced/...` and `variants/...`, scenarios I to Q and ten variants) hold three days of metric series, logs, traces and change events.

### Works today

- **SLO measurement** for all 35 datasets: the error rate after three exclusion rules, the number of requests each rule removed, the burn rate, a four-tier burn-rate ladder with both windows and their data coverage, the 30-day error budget left and how long it lasts at the current burn, the affected services and routes with their own counts, and a timeline. A what-if objective (`?objective=`) and an earlier cutoff (`?as_of=`) re-evaluate the same telemetry.
- **Diagnosis** for all 35 datasets: severity with its reasons, the cause with evidence ids, changes that were ruled out and why, gaps, one question when the evidence does not decide, retry amplification as three numbers, and text in the telemetry that reads like an instruction, flagged and not obeyed. Scenario J is reported as no incident.
- **The safety chain on the diagnosis**: a rollback-target check and eight guards for the action the diagnosis leads to, with every guard's result recorded ([docs/safety-chain.md](docs/safety-chain.md)).
- **A lifecycle table that every incident state change passes.** The ten statuses of the challenge and their transitions are data in `backend/core/lifecycle/table.py`. A move the table does not allow is answered with `409 invalid-transition` and nothing is stored ([docs/architecture/lifecycle.md](docs/architecture/lifecycle.md)).
- **An audit trail, an overview and platform health for the console**, read from the stored events, incidents, worker heartbeat and job table: who decided what and why, the incident load with the decisions waiting on a person, and the three platform alerts evaluated on every read ([docs/api.md](docs/api.md)).
- **Recorded failure drills**: one API instance killed mid-incident with no failed request and a replayed command applied once, and the worker-stall alert firing and clearing with both notifications ([docs/monitoring.md](docs/monitoring.md), records in [docs/evidence/](docs/evidence/)).
- **Commands applied once.** Every command carries an idempotency key. Its receipt, its event and its follow-up job are written in one PostgreSQL transaction, and the receipt can be read from either API instance.
- **Two API instances behind HAProxy.** One instance can be stopped and requests keep being answered by the other.
- **Configuration that is read while the platform runs.** `slo.yaml`, `safety.yaml` and `agent.yaml` apply to the next request. A file that fails validation is rejected, the last valid version stays in force, and `/status` names the file and the reason.
- **Datasets that can be added or regenerated while the platform runs**, with no rebuild and no restart.
- **An architecture test** that fails when anything under `backend/core/` imports a framework, a driver or an adapter.
- **The scenario R replay**: recorded faulty model outputs are run through the output checks, and the run stops at the repeat limit. It executes nothing.
- **A bounded agent loop** (`backend/core/agent/`), selected with `reasoning.loop: agent` in `ports.yaml` (default `single_shot`). The model calls one tool per step: four read-only queries over the telemetry ports (`query_metrics`, `query_logs`, `get_trace`, `list_changes`) and one proposal tool, which ends the loop only when the existing output checks accept it. Before each step the loop checks the kill switch, the incident takeover and the budgets in `backend/config/agent.yaml` (12 steps, 30 tool calls, 60,000 tokens, 300 seconds, at most 2 identical calls, counted per incident across runs). Every call is checked against the allowlist and the tool's JSON schema; an unknown tool or bad arguments is a recorded rejection that the model sees. Telemetry text that reads like an instruction is withheld from the model and flagged in the step. Each step (input digest, reasoning summary, tool, arguments, result digest, guardrail decisions, duration, tokens) is stored in the event stream `agent:<incident id>`, served by `GET /incidents/{id}/trajectory` and shown on the operator incident page. The model is the hosted OpenAI model with tool calling when a key is set, and otherwise a deterministic rules sequence. The recorded faulty outputs of scenario R can be driven through the loop as well (`run_fault_replay`): all nine are sent, each rejection names its guardrail layer, the third copy of the same plan stops the run, and the incident's step budget ends the replay.

- **An autonomy level per incident** (`GET/POST /incidents/{id}/autonomy`). A named SRE sets L0 to L3 from the displayed version, with a rationale; the change is recorded as `autonomy_level_changed` and the incident's held actions are evaluated again at once. The kill switch puts every incident at L0. No model output can raise a level.
- **One action at L3 through the Remediation port**: `circuit_break_single_route` on one affected route (`POST /incidents/{id}/route-actions`), with a dry run and an idempotency key. The safety chain decides each request. At L2 the action is held until a named SRE or platform engineer approves that exact action; at L3 it runs with no approval (`without_approval_at: L3` in `safety.yaml`). The adapter is a simulated cluster, and every record says "simulated".
- **An approval timeout.** The worker escalates a held route action or a plan waiting in `PROPOSED` once the request is older than `approval_timeout.after` (10 minutes in `safety.yaml`). Nothing is approved by waiting; the plan moves to `APPROVAL_TIMED_OUT` (status `ESCALATED`) and the event is `approval_timed_out`.
- **Editing a plan before its release** (`POST /incidents/{id}/plan-edits`). A named SRE or platform engineer changes a value of the proposed plan, with a rationale, from the displayed revision and digest. The safety chain checks the edited values first ("0" is refused as `invalid-rollback-target`). The edit is kept on the proposal and in the `plan_edited` event as a correction: who, role, time, rationale, before and after. The release and the pull request use the edited values, and the old digest is refused with `stale-revision`.

The incident flow with the hosted model (investigation, review, plan) is covered by integration tests that use simulated model responses. The two tests that call the real model are paid and are skipped unless they are switched on.

### Partial

- **The safety chain gates the release and the merge approval.** Releasing a plan (`POST /incidents/{id}/actions`) evaluates the chain again at that moment and is refused with the deciding guard's code unless every hold a person may clear is named in `acknowledged_holds` ([docs/safety-chain.md](docs/safety-chain.md)). Approving the merge (H2) evaluates it again, keeping what the release acknowledged; a hold that appeared since, a refusal, a sync window, the autonomy level or the kill switch stops it. A review records the chain's answer at that moment and decides nothing with it. Closing does not run the chain: it is not an action on the target, and the action it follows has already been applied. Its gate is the measured recovery (`verification-missing` without it). Only corrected Case A reaches the controlled target, so the emergency hold (F) and the controller conflict (G) are exercised on the chain alone, in tests.
- **Controlled recovery exists for one dataset only**, `corrected/scenario-A`, behind an opt-in Compose profile. The Git target is a local repository on a Docker volume, and the recovery is verified against a synthetic workload. No real cluster and no hosted Git service is involved.
- **Rules-mode incidents are planned, not recovered.** An incident on a time-series dataset is investigated by the rules, with no model call. After a reviewer confirms or corrects the finding, the worker builds a deterministic proposal from the reviewed finding with the rules adapter, checks it with the output guardrail and records `PROPOSED`; with no revert candidate the proposal is `escalate` with its reason. No recovery follows: the controlled target accepts only corrected Case A, so a release of a rules proposal is refused (`recovery-disabled` or `target-out-of-scope`). When the dataset names no owner for the scope, the finding's owner is `null` and the gaps say "owner not established".
- **An incident on a request-level dataset needs the hosted model** with the default `loop: single_shot`. Without a key the investigation fails with `provider_not_configured` and the incident waits for manual review (`DEGRADED`, status `NEEDS_REVIEW`). There is no automatic fallback to the rules.
- **The worker uses the agent loop for request-level incidents only.** With `loop: agent`, `process_one` sends the Investigator and Recovery Planner jobs of `original/...` and `corrected/...` incidents through `run_reasoning` in `backend/adapters/reasoning/agent_runner.py`; with no key the rules sequence answers (`agent:rules`) instead of the incident waiting for manual review. A stop of the loop fails the job without a retry and the incident moves to `DEGRADED` with its trajectory kept. Time-series incidents are still decided by the rules with no model call, and the worker's scenario R replay is unchanged: it checks seven outputs and stops. The nine-output replay through the loop runs in the tests. The overview's agent steps, rejections and tokens include the loop's steps.
- **Budgets of the model workflow.** The single-shot workflow enforces twelve steps, 60,000 tokens and 300 seconds per incident; its limit of two identical plans applies only in the scenario R replay. The agent loop enforces all five loop budgets of `agent.yaml`. `max_executed_actions_per_hour: 3` is validated and recorded with each run, but nothing enforces it, because the loop executes no action. The ten-minute approval timeout is enforced by the worker for held route actions and plans waiting for release; a merge approval (H2) still expires after 30 minutes ([ADR 0003](docs/adr/0003-model-proposes-rules-and-people-decide.md)).
- **Ports and adapters.** Ten ports are declared. `ports.yaml` selects the adapter for four of them. The `Notification` port has no adapter, the `Remediation` port has only the simulated cluster, and the incident orchestration lives in an adapter package ([ADR 0001](docs/adr/0001-hexagonal-core.md)).
- **Event history.** Events are append-only and each carries the lifecycle status after it. Incident rows are still updated in place, and only tests rebuild a status from the events ([ADR 0002](docs/adr/0002-postgresql-event-store-and-job-queue.md)).
- **Lifecycle moves that are in the table and not used**: resuming an escalated incident, reopening a resolved one and a failed verification.
- **The Next.js console in Django mode** reads from Django and sends the incident commands through the operator's Django session. Its release lists the holds the safety chain reports for the incident, with the roles that may clear them, and sends the ones the platform engineer ticks as `acknowledged_holds`; the button stays disabled until each is named. Its development mode runs on its own mock data.
- **The live telemetry stack and the monitoring overlay are optional Compose files.** The monitoring overlay (Prometheus, Alertmanager and the local receiver) was started for the recorded alert drill in [docs/evidence/](docs/evidence/); the live telemetry stack was not.

### Not built

- An engineering-manager role. The roles are on-call SRE (`sre`), platform engineer (`platform`) and service owner (`owner:<service>`).
- A notification adapter. Nobody is paged: `page` and `ticket` are values in the SLO report.
- A Remediation adapter other than the simulated cluster for the route action.
- A local model as a backup for the hosted one.
- Any direct rollback. The actions that are executed are the pull request of the controlled recovery and the simulated `circuit_break_single_route`.
- Pull requests against a hosted Git service.

## Run it

The core stack needs Git and Docker Desktop or Docker Engine with the Compose plugin. The two Next.js consoles run separately and use the Node versions given further down.

1. Clone and enter the repository.

   ```bash
   git clone https://github.com/abin0x/cha-bagan-ops-ai.git
   cd cha-bagan-ops-ai
   ```

2. Create `.env` from the example (`copy .env.example .env` on Windows) and set the required database and Django values.

   To run the bounded agent loop, set `loop: agent` under `reasoning` in `backend/config/ports.yaml` before starting the stack. The file is read once at start: after changing it on a running stack, run `docker compose restart api1 api2 worker`. With an OpenAI key the hosted model drives the loop; without one the deterministic rules sequence does. `GET /agent` shows the loop in use under `config.reasoning.loop`.

   ```bash
   cp .env.example .env
   ```

   | Variable | Value |
   |---|---|
   | `DB_PASSWORD` | Any password; PostgreSQL is created with it on first start |
   | `DB_NAME`, `DB_USER` | Keep the values from the example, or choose your own |
   | `DJANGO_SECRET_KEY` | Any long random string |
   | `OPENAI_API_KEY`, `OPENAI_MODEL` | Needed only for incidents on the request-level datasets: a project key and a model available to that project that supports Responses structured outputs. Compose passes both to the worker only. The indicator page, the diagnosis and the offline tests work with the placeholders. |
   | `OPENAI_SERVICE_TIER` | The example requests `fast`. Leave it blank to use the project's default tier. |
   | `CONTROLLED_RECOVERY_ROOT` | Leave empty unless you run the controlled recovery described further down. |

   There are no built-in defaults for the password or the secret key: if `DB_NAME`, `DB_USER`, `DB_PASSWORD` or `DJANGO_SECRET_KEY` is missing or still `CHANGE_ME`, the stack stops at start with a message naming the variable.

   `.env` is ignored by Git. Never commit it.

3. Start the stack. The first start builds the image and applies the database migrations.

   ```bash
   docker compose up -d --build
   ```

4. Check that it is up.

   ```bash
   curl -i http://localhost:8080/readyz
   ```

   The answer has `"status": "ready"`. Repeat the call and the `X-Instance` response header alternates between `api1` and `api2`.

| Address | What |
|---|---|
| http://localhost:8080 | HAProxy in front of the two API instances. The indicator page is at `/` and the signed-in workspace is at `/operator`. |
| http://localhost:8404 | HAProxy status page: which instances are in rotation |
| http://localhost:8001, http://localhost:8002 | Each API instance directly |
| `localhost:55432` | PostgreSQL, for running the tests from the host |

| Endpoint | What |
|---|---|
| `GET /` | Indicator page (server-rendered; the browser calculates nothing) |
| `GET /api/datasets` | Datasets found by listing the fixture directory |
| `GET /api/datasets/<set>/<name>/slo` | Indicator, exclusions, ladder and timeline as JSON. `?objective=0.99` evaluates under another objective; `?as_of=<ISO time>` shows what was known at an earlier moment |
| `GET /api/datasets/<set>/<name>/services` | One entry per service in the dataset directory: its SLO when it is on the edge path, its internal metrics otherwise |
| `GET /api/datasets/<set>/<name>/diagnosis` | Severity, attribution with evidence, ruled-out changes and gaps, retry amplification, the proposed plan with its output check, and the `safety` block. Nothing is executed |
| `GET /services`, `/slo`, `/observations`, `/revisions` | Read paths of the suggested API; each takes `?dataset=<set>/<name>`. See [docs/api.md](docs/api.md) |
| `GET /healthz` | The process is alive |
| `GET /readyz` | Ready to serve; fails only when the database is unreachable, and lists other problems under `degraded` |
| `GET /status` | Which adapter each port uses, the state of each configuration file, and the worker's last heartbeat |

Stop with `docker compose down`. Add `-v` to delete the database volume as well.

## Five-minute tour for a judge

Open the addresses in this order. The figures are the ones the shipped datasets and the shipped configuration give.

1. **The indicator.** http://localhost:8080/?dataset=corrected/scenario-A
   4,260 of 30,000 eligible requests failed, which is 14.2% and a burn of 142 times the budget. The card *30d error budget left* reads 98.356%: these five minutes spent 1.644% of the month's budget, and at this burn the rest runs out in about 4 hours 59 minutes. *Affected services and routes* lists the three `payments-api` routes, each with its own request count and error rate. The page also shows what each exclusion rule removed and, for each of the four tiers, the long and the short window with the share of the window that has data.

2. **The same raw numbers, a different answer.** http://localhost:8080/?dataset=corrected/scenario-B
   The raw numbers are the same as in scenario A: 4,260 of 30,000 requests failed. Here 4,242 of the failures were canary traffic. After the exclusion 18 of 25,758 failed (0.07%, burn 0.7) and no tier fires.

3. **A what-if objective.** http://localhost:8080/?dataset=corrected/scenario-A&objective=0.99
   At 99% the burn is 14.2, just under the 14.4 of tier 1, so tier 1 is quiet. Tiers 2 to 4 still fire; they are ticket tiers, so the alert route is `ticket` and nothing pages. With `&objective=1` there is no budget and the burn is reported as undefined; nothing is divided by zero.

4. **A diagnosis.** http://localhost:8080/api/datasets/corrected/scenario-A/diagnosis
   `attribution.cause` names `DestinationRule/ledger-service` with the two fields of one commit (`CFG-014`, `CFG-014b`), and `attribution.ruled_out` lists the older revision of the same field as superseded. `safety` shows eight guard results. The action is held by `human_recency`, because a human change took effect nine minutes before the decision.

5. **Four datasets a naive rule gets wrong.** In each, read `attribution` and `safety`.
   - http://localhost:8080/api/datasets/corrected/scenario-D/diagnosis The only configuration change (retries) is listed under `amplifiers`. The cause is the dependency `ledger-service`. `amplification` gives 11.111% failed attempts, 3 attempts per failed request and a load of 1.08 times.
   - http://localhost:8080/api/datasets/corrected/scenario-H/diagnosis An earlier rollback made things worse (`prior_remediation.outcome` is `worse`). The previous value `0` is refused as a rollback target before any guard runs: `safety.action.offered` is `false` and the error code is `invalid-rollback-target`.
   - http://localhost:8080/api/datasets/corrected/scenario-G/diagnosis The `self_heal` guard refuses, because a GitOps controller is putting its own state back on the same object. The status is `ESCALATED` with `controller-conflict`.
   - http://localhost:8080/api/datasets/advanced/scenario-J/diagnosis `incident` is `false`. The recent commit is ruled out, and the older, tighter pool limit is listed under `attribution.latent_risks`.

6. **Which adapters and which configuration are in force.** http://localhost:8080/status

7. **One configuration edit that changes a decision, with no restart.** In `backend/config/slo.yaml` change `long_window_history: observed` to `long_window_history: clean_prior` and save. Reload the address of step 1. No tier fires any more: the one-hour reading falls from 142 to 11.83, under 14.4. The diagnosis of step 4 goes from `SEV-1` to `SEV-3`. Both API instances answer with the new policy within a second. Put the file back with `git checkout -- backend/config/slo.yaml`. If you write a value the policy does not allow, the last valid policy stays in force and `/status` names the file and the reason.

8. **Swapping one adapter in `ports.yaml`.** In `backend/config/ports.yaml` change `adapter: rules` under `reasoning` to `adapter: fault`, then run:

   ```bash
   docker compose restart api1 api2 worker
   ```

   `/status` now shows `"reasoning": "fault"`, and the diagnosis of step 4 has `proposal.adapter` equal to `fault`. The proposal is now one of the recorded faulty model outputs of scenario R, replayed in turn on each request. `proposal.violations` lists what the output check found in it, for example `malformed-json`, and a faulty output has `proposal.accepted` equal to `false`. A second swap to try: `adapter: system` under `clock` makes every dataset evaluation answer `409 time_bases_differ`, because the wall clock is days away from the telemetry. Put the file back with `git checkout -- backend/config/ports.yaml` and restart the three services again.

9. **Stopping one API instance.**

   ```bash
   docker compose stop api1
   curl -i http://localhost:8080/readyz      # repeat: every answer is 200 with X-Instance: api2
   docker compose start api1
   ```

   http://localhost:8404 shows `api1` as down and then up again. In the run of 5 December 2026 it was back in rotation about six seconds after the start command.

10. **The signed-in workflow (optional, needs an account).** Create an SRE in an interactive terminal, then open http://localhost:8080/operator.

    ```bash
    docker compose exec api1 python manage.py create_operator alice --role sre
    ```

    Start `advanced/scenario-I`. It needs no model key. When the worker has finished, the finding names the change with its evidence; confirm it. The incident moves to `PLANNING` and, on the next worker pass, to `PROPOSED` with a rules-based proposal; it goes no further, as the Partial list says. The sections further down describe the hosted-model flow and the controlled recovery of corrected Case A.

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
| Autonomy | Reverting through a pull request needs level L1 and an approval; a direct rollback needs L2. The shipped level is L1. A named SRE may set another level on one incident, with a rationale. At L2 `circuit_break_single_route` is held until a named person approves that exact action; at L3 it runs with no approval, and it is the only action that does. The kill switch puts every incident at L0. | `autonomy`, `actions` and `without_approval_at` in `safety.yaml`; the incident's level from `POST /incidents/{id}/autonomy` |
| Lifecycle | Ten statuses. The running flow keeps sixteen finer states, each mapped to one status. An investigation that finds no incident has no status. | `backend/core/lifecycle/table.py` and `phases.py` |
| Readiness | `/readyz` fails only when the database is unreachable. A stopped worker or a rejected configuration file is listed under `degraded` and the instance stays in rotation. | `backend/entrypoints/api/health.py` |
| Answer hints in the fixtures | The fixture index and the commentary keys inside each file are never read by decision code. Datasets are found by listing the directory. | `backend/adapters/fixtures/part1.py` |
| Datasets that change | The fixture directory is listed, and each file checked for a change, at most once a second. A file that cannot be parsed is refused with `503 dataset-unreadable`; its earlier content is never served in its place. | `metrics_query.recheck_seconds` in `ports.yaml` |

## Tests

From the host (Python 3.12), against the PostgreSQL that Compose started. The settings read the `.env` file at the repository root, so no extra variables are needed.

```bash
cd backend
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt    # .venv/bin/pip on Linux and macOS
.venv/Scripts/python -m pytest -q
```

The quick subset leaves out the tests that need PostgreSQL and the one that regenerates the fixtures:

```bash
.venv/Scripts/python -m pytest -q tests/architecture tests/unit tests/contract tests/replay -m "not slow"
```

Faster runs:

- `-n 4` spreads the tests over four processes (pytest-xdist); each gets its own test database (`..._gw0` to `..._gw3`).
- `DB_TEST_NAME=test_<name>` gives a checkout its own test database, so two checkouts can run the suite at the same time.
- `--lf` runs only the tests that failed last time; `--ff` runs them first and then the rest.
- The test run uses a fast password hash and `synchronous_commit=off` on its own connections (`backend/tests/conftest.py`); the application keeps its defaults.

```bash
DB_TEST_NAME=test_chabagan_main .venv/Scripts/python -m pytest -q -n 4
```

Results of a run on 5 December 2026 at commit `08c912c`:

| Run | Passed | Skipped | Expected failure | Time |
|---|---|---|---|---|
| Full suite | 1,844 | 2 | 1 | 7.5 to 12 minutes |
| Quick subset | 1,671 (3 deselected) | 0 | 1 | about 3.5 minutes |
| Full suite with `-n 4`, after the agent loop (5 December, 08:45) | 2,007 | 2 | 1 | 4 minutes 45 seconds |

The two skipped tests call the hosted model and cost money. They run only with `RUN_LIVE_OPENAI=1` (`python -m pytest -q -m live_openai`). The expected failure records an open defect: when a configuration file is rejected, the reason can repeat the offending value (`backend/tests/unit/test_config_store.py`).

The image also contains the tests, so the suite can be started inside a container with `docker compose run --rm --no-deps api1 pytest -q`. The figures above are from the host run.

| Directory under `backend/tests/` | What it holds |
|---|---|
| `architecture/` | The boundary rule: nothing under `backend/core/` imports a framework, a driver or an adapter, or uses a dynamic import |
| `unit/` | The SLO engine, attribution, severity, each safety guard, the lifecycle table, configuration loading, the agent loop and each of its budgets, `agent.yaml` |
| `contract/` | The `Reasoning` port: the same tests for each adapter. The three agent models (rules, fault, and OpenAI against a stubbed HTTP layer) |
| `replay/` | Shipped datasets evaluated from start to end: the decisions for the time-series datasets, the safety decision for every dataset, lifecycle event streams, and the agent loop on scenario A, on the prompt-injection dataset and on the recorded faulty outputs |
| `integration/` | PostgreSQL: event store, command receipts, the incident flow with simulated model responses, controlled recovery, worker crash, the agent trajectory route and page, the kill switch and takeover stopping the loop |

## Documentation

| Document | Content |
|---|---|
| [docs/api.md](docs/api.md) | Every route, its fields and its error codes |
| [docs/safety-chain.md](docs/safety-chain.md) | The eight guards, their order, and the decision for each shipped dataset |
| [ADR 0001](docs/adr/0001-hexagonal-core.md) | Hexagonal core with ports and adapters |
| [ADR 0002](docs/adr/0002-postgresql-event-store-and-job-queue.md) | PostgreSQL as event store and job queue, no Celery or Redis |
| [ADR 0003](docs/adr/0003-model-proposes-rules-and-people-decide.md) | The model proposes; rules and people decide |
| [ADR 0004](docs/adr/0004-decision-time-from-telemetry.md) | Decision time comes from the telemetry, not the wall clock |
| [ADR 0005](docs/adr/0005-safety-chain.md) | Safety chain as ordered guards with configuration |
| [docs/architecture/c4.md](docs/architecture/c4.md) | C4 system context and container diagrams |
| [docs/architecture/lifecycle.md](docs/architecture/lifecycle.md) | The ten statuses, the running states and the allowed moves |
| [docs/reasoning-port.md](docs/reasoning-port.md) | The request and answer of the `Reasoning` port for the `rules` and `fault` adapters |
| [docs/architecture/README.md](docs/architecture/README.md) | Design background. Some of these pages are plans, and parts of them were not built; the ADRs above describe the code |

## More to run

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

This flow needs a model key in `.env`.

1. Start the stack with the worker credentials configured. Create a named operator in an interactive terminal. The command prompts for a password.

   ```sh
   docker compose exec api1 python manage.py create_operator alice --role sre
   ```

   To give a separate reviewer access to payment incidents, create their account with `--role owner --service payments-api`. For a native installation run `python manage.py migrate` in `backend/`, create the account there, and start `python manage.py run_worker`. The worker reads its model settings from the project's ignored `.env`. Values set in the worker process environment take precedence. Restart the native worker after editing the file, or run `docker compose up -d --build worker` with Compose.

   The example file names a model in `OPENAI_MODEL` and requests the `fast` service tier for both model roles, the Investigator and the Recovery Planner. The incident JSON records the requested tier and, when the provider reports it, the tier that served each response. The provider's price for a tier is on its own pages: [model page](https://developers.openai.com/api/docs/models/gpt-6.2-sol) · [fast mode guide](https://developers.openai.com/api/docs/guides/fast-mode).

2. Open [the Django operator workspace](http://localhost:8080/operator), sign in as the SRE and start `corrected/scenario-A`. The default cutoff is 02:05 Bangladesh time and the covered five-minute window contains 4,260 failures in 30,000 eligible payments. An earlier cutoff creates a separate snapshot. At 02:01 the Investigator cannot cite totals that first become available at 02:05.

3. Open the finding and inspect its citations, owner and alternative explanation. At the first human decision (H1) the named SRE or scoped owner can confirm it, supply a supported correction, or decline with a reason. Acceptance saves the reviewed revision and queues the Planner in one transaction. Refreshing the incident reopens the stored proposal, including its target, field values, expected payment signal, verification and contingency.

Check `worker.openai_configuration` on `/status` to see whether a recent worker heartbeat reported a key and model. The incident records the result of each model attempt.

The handoff integration test uses PostgreSQL and simulated model HTTP responses. The paid acceptance tests use the worker's configured project and a pytest test database. On PowerShell, run the following from `backend/`.

```powershell
$env:RUN_LIVE_OPENAI = "1"
python -m pytest -q -m live_openai
Remove-Item Env:RUN_LIVE_OPENAI
```

### Run an advanced investigation

1. Start the stack. Sign in at `/operator` as an on-call SRE using the account setup above.
2. Select an `advanced/` or `variants/` dataset. An optional `as_of` timestamp selects the evidence cutoff. The default is the dataset's final decision time.
3. Open the saved investigation after the worker finishes. Inspect its severity, evidence citations, candidate changes, availability and latency, and any evidence request. For example, J records a measured within-objective result, L identifies a dependency, and P asks for missing change evidence.
4. Confirm a supported finding or record a cited correction or decline. The named review stays in the incident history. Acceptance queues the rules-based planner; the worker saves a checked proposal and records `PROPOSED`. This rules workflow stops at the proposal.

The five-minute impact uses complete adjacent counter samples. The supplied series end one sample before the exclusive window end, so the final snapshot typically covers four of the five minutes. The longer diagnosis evaluates the recorded history separately. The PostgreSQL-backed `backend/tests/integration/test_investigator_handoff.py` exercises the saved path for all nine cases and ten variants.

To exercise Case R, select `agentic/scenario-R` in the same workspace. The worker saves the fault inputs, records each guard result, and escalates when the same plan recurs for the third time in the sequence. The replay creates no recovery effect. The global kill switch and incident takeover forms require a named SRE and a reason. They pause new work and preserve the history of already admitted work.

### Run the controlled Case A recovery

1. Set `CONTROLLED_RECOVERY_ROOT=/var/lib/cha-bagan-recovery` in the Compose `.env` and start the controller alongside the existing stack. Create a named platform engineer account in addition to the SRE who reviews the finding and closes the incident.

   ```sh
   docker compose --profile controlled-recovery up -d --build
   docker compose exec api1 python manage.py create_operator morgan --role platform
   ```

   On a native installation, set `CONTROLLED_RECOVERY_ROOT` to the same absolute local directory for Django, the worker and the controller. Run `python manage.py migrate` and start `python manage.py run_recovery_controller` alongside `python manage.py run_worker`. The target uses the `git` executable on `PATH`.

2. Complete H1 in the [Django operator workspace](http://localhost:8080/operator) on the default 02:05 snapshot of `corrected/scenario-A`. As the platform engineer, open the saved proposal. Above the button the page lists the holds active now, one checkbox each (for this dataset a recent human change and an owner not established); tick each one you accept and select **Open recovery PR**. The worker creates an isolated local Git repository for this incident and opens one ref-backed pull request with the reviewed ledger patch. At the second human decision (H2), review the displayed diff, base SHA and head SHA, then approve that exact version.

3. The worker validates the parent, file scope and manifest changes for the approved Git revisions. It merges conditionally and waits for the independent controller to record the applied revision. The controller counts outcomes on synthetic payment bursts against the loaded connection pool limits. The workspace displays the difference between a Git merge and a recorded application.

4. After five consecutive covered one-minute windows at the original payment objective, sign in as the on-call SRE. Acknowledge the measured verdict and close at the third human decision (H3). The closure records the SRE, applied revision, healthy hold and observed-window budget. The historical 4,260/30,000 counts come from the Case A fixture. The post-change counts come from the controlled synthetic workload.

The release and the merge approval each evaluate the safety chain again when they are sent; the closure does not. A release that names no holds is answered 409 `recent-human-change`, leaves an audit event and keeps nothing under its key. `backend/tests/integration/test_controlled_recovery.py` drives these same sessions, worker and controller commands against PostgreSQL and an isolated local Git repository. It advances test time through the hold and checks that a missing sample breaks the streak and a changed base invalidates H2.

### Verify the local telemetry pipeline

This part is optional and was not started for the checks recorded in this file.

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

### Changing the configuration

`backend/config/slo.yaml` (objective, exclusion rules, ladder tiers, `tier_comparison`, `long_window_history`), `backend/config/safety.yaml` (guard order and thresholds) and `backend/config/agent.yaml` (the agent loop's budgets and tool allowlist) are mounted into the containers and read on every request. Edit one and reload the page. An invalid edit leaves the last valid version in use and reports the rejection on `/status`.

`backend/config/ports.yaml` chooses the adapter behind each port, and `reasoning.loop` chooses between the single-shot workflow and the agent loop. It is applied when a process starts. After changing it, run `docker compose restart api1 api2 worker`.

`backend/config/mechanisms.yaml` (the attribution table, the severity rules and the instruction patterns) is also read on every request, but it is copied into the image and not mounted. In the Compose stack an edit needs `docker compose up -d --build`.

### Adding or changing datasets

`backend/fixtures` is mounted read-only into both API instances and the worker, and is read while they run. No rebuild and no restart is needed; a new or changed file is served within a second.

Drop in a file. The dataset id is `<directory>/<file name without its ending>`; a request-row file ends in `.compact.json`, a time-series file in `.json`.

```bash
mkdir -p backend/fixtures/judge
cp my-dataset.compact.json backend/fixtures/judge/        # then: curl http://localhost:8080/api/datasets
curl http://localhost:8080/api/datasets/judge/my-dataset/diagnosis
```

Regenerate every dataset with another seed, in place (Python 3.10+, standard library only):

```bash
python backend/tools/make_fixtures.py --seed 7 --out backend/fixtures
```

Without Python on the host, the same through the image:

```bash
docker compose run --rm --no-deps -v "$PWD/backend/fixtures:/out" api1 python tools/make_fixtures.py --seed 7 --out /out
```

Both API instances read the same directory, so they give the same figures. While a file is being written a request for it gets `503 dataset-unreadable` with the file name and the reason; nothing is answered from the earlier content, and the next request after the write succeeds. `git checkout -- backend/fixtures` brings the shipped set back. Do not regenerate while the test suite runs: the tests read the same directory.

### Failover runners

Step 9 of the tour stops one API instance by hand. `docker compose stop worker` leaves `/readyz` ready and lists `worker` under `degraded`.

For the check with Chromium, two Django replicas, native PostgreSQL and HAProxy, use the [native failover runner](docs/r17-failover.md). It checks that the signed-in browser retains its session, the survivor returns the original command receipt, and concurrent duplicate reviews create a single event. The [Compose failover runner](docs/failover.md) also exercises worker and database interruptions. The [Phase 3 verification record](docs/phase-3-verification.md) describes earlier runs and their coverage.

### Deployment scope

The supplied Compose configuration is for a local or isolated judge environment with synthetic payments. It publishes diagnostic ports and uses one HAProxy instance and one PostgreSQL instance. Public operation requires TLS, secure session and CSRF cookies, restricted hosts and origins, and private database, API replica, admin and telemetry ports. The controlled Case A executor writes local Git refs in its own target. General production GitOps, multi-host failover and restoration still require deployment-specific verification.

## Layout

| Path | Content |
|---|---|
| `backend/core/` | Domain core: SLO engine, attribution, severity, safety chain, lifecycle table and the port interfaces. Standard library only |
| `backend/adapters/` | Implementations of the ports: clocks, configuration files, fixture and live telemetry, reasoning (`openai`, `rules`, `fault`), persistence, the local Git target |
| `backend/entrypoints/` | The HTTP API with the operator pages, and the worker and controller commands |
| `backend/config/` | Django settings, the composition root (`container.py`) and the four configuration files: `ports.yaml`, `slo.yaml`, `safety.yaml`, `mechanisms.yaml` |
| `backend/fixtures/`, `backend/tools/` | Challenge datasets and their scripts |
| `backend/tests/` | Architecture, unit, contract, replay and integration tests, and the acceptance-case files |
| `frontend/` | Main Next.js console and its mock API for local development |
| `apps/web/` | Standalone read-only fixture console and its local acceptance harness |
| `deploy/` | HAProxy, telemetry pipeline and monitoring configuration |
| `simulator/` | Optional payments simulator for the live telemetry stack |
| `tools/telemetry/` | Checks for the optional telemetry pipeline |
| `docs/` | API contract, safety chain, decision records, diagrams and verification runbooks |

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
