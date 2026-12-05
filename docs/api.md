# Backend API

The Django backend implements the dataset reads and the incident workflows below. The [main console mapping](../frontend/docs/API_MAPPING.md) describes its browser API. Use the [Django operator workspace](http://localhost:8080/operator) to exercise signed-in commands. The optional [fixture console](../apps/web/README.md) has its own acceptance adapter.

The local base URL is `http://localhost:8080`, where HAProxy balances two API instances. Timestamps use ISO 8601 with offsets. The server computes the figures.

## Paths

- **Dataset paths** use `/api/datasets/…`. These paths are available directly on the Django origin.
- **Contract paths** such as `/services`, `/slo` and `/incidents` live at the backend root. In local Next.js ingress, `/api/:path*` strips one prefix at build-time configuration. The main console's dataset reads use their Django paths directly.

## Exists now

| Method | Path | Returns |
|---|---|---|
| GET | `/api/datasets` | Catalog and clock. Compact datasets use `original/<name>` and `corrected/<name>`. Time-series datasets use `advanced/<name>` and `variants/<name>`. The configured live profile adds a `live/<service>` entry. |
| GET | `/api/datasets/<set>/<name>/slo` | Indicator, exclusions (removed count and the rate without each rule), four-tier ladder with both long-window readings, alert route (`page`, `ticket`, `none`), `error_budget` and `affected` (below), per-minute timeline, time base. `?objective=0.99` and `?as_of=<time>` re-evaluate the stored telemetry |
| GET | `/api/datasets/<set>/<name>/services` | One entry per service in the dataset directory: `basis` (`edge_requests`, `no_edge_observations`, `internal_metrics_only`), its SLO report or `null`, and the internal metric series that name it |
| GET | `/api/datasets/<set>/<name>/diagnosis` | Severity with reasons (a firing tier names its threshold), alert route, `error_budget`, `affected`, attribution (cause, mechanisms, amplifiers, ruled-out changes, evidence ids, gaps, question, blast radius, prior remediation, rollback-target check), the three amplification numbers, the Reasoning adapter's proposal with the output check, and the `safety` block (below). Nothing is executed |
| GET | `/services?dataset=<id>` | Contract path: directory, owner, edge-path membership, emergency pattern |
| GET | `/revisions?dataset=<id>&object=<Kind/name>` | Contract path: configuration revisions with author, message, commit, merge and sync times. Errors: 400 `invalid-field`, 404 `not-found` |
| GET | `/slo` | Contract path: objective, window, `opening_budget_spent`, exclusion rules, ladder with the action per tier, `page_threshold`. With `?dataset=<id>` the evaluation is included; `?objective=` evaluates under another objective |
| GET | `/observations?dataset=<id>` | Contract path: request counts by route, service and outcome (with retry, canary and shed counts), metric series, log lines, spans |
| GET | `/` | Server-rendered indicator and SLO report. |
| GET | `/healthz`, `/readyz`, `/status` | Process liveness, database readiness, degraded checks, active adapters, worker state and configuration status. |
| GET | `/metrics`, `/metrics/slo` | Prometheus metrics for the platform and configured live SLO source. |
| GET/POST | `/incidents` | List incidents visible to this operator, or start an investigation as an SRE with `dataset_id` and optional timezone-qualified `as_of`. Compact datasets use the hosted Investigator. Advanced and variant datasets use a rules diagnosis frozen at the selected cutoff. Select `agentic/scenario-R` to replay model guardrails against corrected Case A evidence. |
| GET | `/incidents/{uuid}` | Snapshot, impact, priority, evidence IDs, gaps, finding, review, proposal and proposal digest, controlled recovery, jobs and event history. `investigation_mode` identifies the source. The advanced `diagnosis` appears after the worker publishes its validated result. List items and this projection carry `status` (one of the ten lifecycle statuses, or `null` for an investigation that found no incident), `phase` (the running state) and `state` (the same value as `phase`, kept for existing clients). Each `history` entry carries `payload.lifecycle` with both. [Mapping](architecture/lifecycle.md) |
| POST | `/incidents/{uuid}/attribution` | Named H1 review. Supply `decision` (confirm, correct, decline), `finding_revision` and `evidence_digest`. Decline requires a rationale. Correct requires a rationale and a complete, supported replacement in `correction`. |
| POST | `/incidents/{uuid}/actions` | Platform engineer releases a reviewed corrected Case A proposal to the opt-in controlled target with `plan_revision`, `plan_digest` and, when holds a person may clear are active, `acknowledged_holds` naming each of them. The safety chain is evaluated again at this moment (`docs/safety-chain.md`). Queues one pull request. |
| POST | `/incidents/{uuid}/approvals` | Platform engineer approves H2 with `decision=approve`, `stage=merge`, `pr_id`, `repository`, `target`, `plan_revision`, `base_sha`, `head_sha` and `diff_digest`. The safety chain is evaluated again at this moment, keeping the holds the release acknowledged. The worker requires matching CI and conditionally merges the actual Git refs. |
| POST | `/incidents/{uuid}/verification` | On-call SRE acknowledges the independently measured verification using the displayed `verification_digest`. |
| POST | `/incidents/{uuid}/closure` | On-call SRE closes at H3 using the acknowledged `verification_digest`. The server rechecks the applied revision, hold and budget evidence. |
| GET | `/commands/{key}` | The original accepted command event, visible to its author while the session retains incident access. Returns `key`, `incident_id`, `command`, `event_seq`, `event_type`, `accepted_at` and an `effect_id` if the event assigned one. |
| GET/POST | `/operator` | Signed-in Django workspace for incident creation, H1 review, controlled Git recovery and measured closure forms. Sign in at `/operator/login`. |
| GET/POST | `/control/kill-switch` | Named SRE reads or changes the shared stop. Submit `active`, the observed `version` and a rationale. |
| GET/POST | `/incidents/{uuid}/takeover` | Same versioned control for a single incident. |
| POST | `/agent/fault-replay` | Starts the same audited Case R job as the incident picker, using a named SRE and idempotency key. |

The incident routes authenticate a named Django session (`cb_operator_session`). Send `X-CSRFToken` from the `cb_operator_csrf` cookie on JSON writes. Incident commands take an `Idempotency-Key` of up to 128 characters. First acceptance returns 202 and a receipt. An exact replay returns 200. A stale revision or conflicting key returns 409. Stop and takeover instead use the control's observed version. Access follows the server-side `sre`, `owner:<service>` and `platform` groups. The Django forms handle these values automatically.

Read a receipt on either replica after a lost response. If the same operator reused the key across routes or incidents, pass `incident_id` and `command` to disambiguate. Command filters are `start`, `review`, `release`, `h2`, `acknowledgment` and `closure`. The console can use `incident` and `route` with the command's HTTP route suffix. An ambiguous lookup returns 409 `ambiguous-receipt`. A key without a visible accepted event returns 404. Add `include_attempts=1` to inspect the duplicate and conflicting attempts recorded against the accepted event.

For rules investigations, the worker records `AWAITING_REVIEW` for a supported finding, `NEEDS_REVIEW` for an unresolved result, and `NO_INCIDENT` for a measured result within the objective. H1 confirmation or a supported correction queues the rules planner and records `PLANNING`. The worker then builds a deterministic proposal from the reviewed finding and the diagnosis saved with the evidence, using the rules adapter and no hosted call, checks it with the output guardrail and records `PROPOSED`. Without a revert candidate the proposal is `escalate` with its reason. A plan that fails the check is not saved: the incident records `NEEDS_REVIEW` with the violations. A rules finding carries `"owner": null` and an `owner not established` gap when the service directory names no owner for the scope. The saved diagnosis retains the original rules result alongside the named decision and evidence digest.

Advanced and variant runs accept the optional Boolean `reuse_prior_review` on `POST /incidents`, enabled by default. Once the Investigator finishes, `review_advice` records the operator’s review recommendation and any compatible source correction. The current citations resolve inside the current incident. Changing this setting leaves the evidence digest and underlying finding intact. Reviewed incidents expose a `post_incident_review` draft with measured impact, the human decision, known recovery observations, and open questions. [Correction replay and evaluation](learning.md)

Case R saves the bounded fault vectors and the digest from `reasoning.faults_file` with the incident. Worker restarts use those saved inputs. Each committed step records the vector ID, guard decisions and cursor. The first two equivalent proposals remain held in the simulation. The third triggers the repeat limit and escalates to `NEEDS_REVIEW`, with the remaining vector count recorded. The replay produces zero remediation effects.

For hosted roles, the worker admits up to three attempts within a 120-second retry window. It observes a valid `Retry-After` when the next attempt fits inside that window. Terminal failures enter `DEGRADED` with the classified failure, saved evidence, and a manual-review outcome in history. An investigator outage leaves an evidence-backed abstention open for a named operator's correction. Correcting a manual-review incident records a human decision without dispatching another model job.

The controlled `recovery` projection includes the stable `effect_id`, actual Git `pr` and `diff`, H2 `grant`, `ci`, `merge`, `applied` revision, and the measured `verification`, `acknowledgment` and `closure`. Recovery is enabled for corrected Case A when configured. Historical impact comes from the fixture and post-apply measurements come from the isolated synthetic workload.

## Response errors

| Status | `error` | When |
|---|---|---|
| 400 / 422 | `bad_request`, `invalid-field` | Invalid read input or command payload. |
| 401 / 403 | `authentication-required`, `forbidden` | Missing named session, insufficient role or CSRF rejection. Django's CSRF middleware may return an HTML response. |
| 404 | `unknown_dataset`, `unknown-dataset`, `not-found` | Missing dataset or a resource outside the operator's scope. |
| 409 | `time_bases_differ`, `stale-revision`, `idempotency-conflict`, `invalid-transition`, `verification-missing`, `automation-paused`; on a release or an H2 approval also the safety chain's codes (`recent-human-change`, `emergency-change`, `ownership-not-established`, `approval-missing`, `controller-conflict`, `sync-window`, `already-applied`, `blast-radius`, `autonomy-level`, `invalid-rollback-target`) and `plan-mismatch`, with `reasons`, `holds` and `clearable_holds` | Time, state, revision, receipt, recovery or control conflict. |
| 503 | `configuration-unavailable`, `telemetry-unavailable` | A required configuration or signal is unavailable. |
| 503 | `dataset-unreadable` | The dataset file is there but cannot be parsed, usually because it is still being written. Body carries `dataset`, `file` and the reason. Nothing is answered from an earlier version of the file; the same request works once the file is complete. |

`invalid-transition` is the wrong-status conflict. It is also returned when a command asks for a move the lifecycle table does not allow; nothing is stored for such a request, so the same key can be sent again later.

The fixture directory is read while the platform runs: a file that is added, changed or removed shows in `/api/datasets` and in every dataset path within `recheck_seconds` (one second, `backend/config/ports.yaml`), with no restart.

In a diagnosis, `safety` is the safety chain's answer for the action the diagnosis leads to, computed at the moment of the request (`docs/safety-chain.md`): `applicable`; `action` (`action`, `target`, `level`, `path`, `changes`, `plan_key`, and `offered`, which is false for an action that was considered and may not be shown as an option); `rollback_target` (the check made before the chain); `chain_run`; `guards`, eight entries in the policy's order, each with `position`, `guard`, `outcome` (`pass`, `hold`, `refuse`), a one-line `reason`, `evidence` ids, `cleared_by` and `details`; `deciding_guard`; `outcome` (`proceed`, `hold`, `refuse`, `no_action`, `not_applicable`); `status` (the lifecycle status that follows); `reason`; `error_code` (what a command to execute would be answered with now: `approval-missing`, `recent-human-change`, `emergency-change`, `controller-conflict`, `sync-window`, `already-applied`, `blast-radius`, `autonomy-level`, `invalid-rollback-target`); `autonomy` (configured level, level in force, kill switch); and the `policy` values used. The block also lists `clearable_holds`, and each guard carries `acknowledged`. The release command returns the same codes when it is stopped; an incident in `PROPOSED` shows the holds active now as `release_safety` in `GET /incidents/{uuid}`.

In an SLO report and in a diagnosis, `error_budget` is the budget of the policy's window (R1): `status` (`ok`, or `no_budget` at an objective of 100%); `window` (`30d`); `allowed_error_rate`; `observed` (telemetry time before the decision time); `opening_spent` (declared in `slo.yaml` as `opening_budget_spent`, not measured); `spent` (by the failures in the telemetry: the burn times the covered share of the window); `remaining` (1 minus both, below 0 when overspent); `exhausted`; `allowed_failures` (the whole budget in failed requests at the observed traffic); `time_left_seconds` and `time_left_text` (at the current burn, `null` when nothing burns); and `basis_text`. Every share has a `_text` form.

In an SLO report and in a diagnosis, `affected` is the affected set (R3): `basis` (`request_rows`, or `series` with no route list); `rule` (a service or route is affected when its user-visible error rate is above the rate the objective allows); `requests`, `errors` and `error_rate_text` for the indicator as a whole; `users` (`null`: the rows carry no user or session id) and `users_text`; `affected_services`; `affected_routes` (`service`, `route`); and `services` and `routes`, every one seen, affected first, each with `affected`, `requests`, `errors`, `error_rate`, `error_rate_text`, `excluded` and `excluded_errors`. The route counts add up to the indicator.

In a diagnosis, `attribution.untrusted_instructions[].excerpt` quotes the flagged passage in whole words. An end where text was left out carries `...`; an end that reaches the end of the text carries nothing.

The `time_bases_differ` response from a dataset SLO endpoint reports `automatic_action_allowed: false`. With a last valid configuration available, the backend continues to serve it after rejecting a change. See `/status` for file-level detail and `/readyz` for degraded configuration status.

## Main console integration

The local mock API serves the full Next.js UI walkthrough from sample state. When configured for Django, the main console can read SLOs, diagnoses, observations, services, revisions and platform probes. Use the Django workspace for the authenticated incident workflow and its effective permissions. The mock API also supplies demo session, overview, aggregate history, agent settings and replay screens whose Django contracts are still incomplete. Missing Django paths surface as unavailable in the console. See the [main console README](../frontend/README.md) for both modes and the [architecture notes](architecture/README.md) for design proposals.
