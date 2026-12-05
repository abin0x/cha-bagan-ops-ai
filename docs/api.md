# Backend API

The Django backend implements the dataset reads and incident workflows below. Use the [Django operator workspace](http://localhost:8080/operator) or the [main console](../frontend/README.md) in Django mode to exercise signed-in commands. The optional [fixture console](../apps/web/README.md) has its own acceptance adapter.

The local base URL is `http://localhost:8080`, where HAProxy balances two API instances. Timestamps use ISO 8601 with offsets. The server computes the figures.

## Paths

- **Dataset paths** use `/api/datasets/…`. These paths are available directly on the Django origin.
- **Contract paths** such as `/services`, `/slo` and `/incidents` live at the backend root. In local Next.js ingress, `/api/:path*` strips one prefix at build-time configuration. The main console's dataset reads use their Django paths directly.

## Exists now

New hosted investigations use Luna first. A validated actionable finding queues the Sol Planner directly. When Luna cannot resolve the diagnosis, the worker can issue the selected evidence read and give the Sol Investigator one higher-context attempt. If both attempts are inconclusive, an SRE or scoped owner can resolve the diagnosis at H1. A controlled Git effect requires its own H2 grant.

`POST /incidents` accepts optional `reasoning_mode`. The default uses the fixture’s native mode. Use `hosted` for model-backed advanced investigations, `baseline` for the compact historical handoff, or `scripted` for the keyless Case A walkthrough at its default cutoff. The authenticated incident detail includes admission provenance, lesson lookups, provider receipts and a metering scorecard. [Lesson retrieval](lesson-retrieval.md)

| Method | Path | Returns |
|---|---|---|
| GET | `/api/datasets` | Catalog and clock. Compact datasets use `original/<name>` and `corrected/<name>`. Time-series datasets use `advanced/<name>` and `variants/<name>`. The configured live profile adds a `live/<service>` entry. |
| GET | `/api/datasets/<set>/<name>/slo` | Indicator, exclusions (removed count and the rate without each rule), four-tier ladder with both long-window readings, alert route (`page`, `ticket`, `none`), per-minute timeline, time base. `?objective=0.99` and `?as_of=<time>` re-evaluate the stored telemetry |
| GET | `/api/datasets/<set>/<name>/services` | One entry per service in the dataset directory: `basis` (`edge_requests`, `no_edge_observations`, `internal_metrics_only`), its SLO report or `null`, and the internal metric series that name it |
| GET | `/api/datasets/<set>/<name>/diagnosis` | Severity, alert route, attribution with evidence and gaps, retry amplification, the checked proposal and the ordered safety assessment. This is a read-only projection. |
| GET | `/services?dataset=<id>` | Contract path: directory, owner, edge-path membership, emergency pattern |
| GET | `/revisions?dataset=<id>&object=<Kind/name>` | Contract path: configuration revisions with author, message, commit, merge and sync times. Errors: 400 `invalid-field`, 404 `not-found` |
| GET | `/slo` | Contract path: objective, window, exclusion rules, ladder with the action per tier, `page_threshold`. With `?dataset=<id>` the evaluation is included; `?objective=` evaluates under another objective |
| GET | `/observations?dataset=<id>` | Contract path: request counts by route, service and outcome (with retry, canary and shed counts), metric series, log lines, spans |
| GET | `/` | Server-rendered indicator and SLO report. |
| GET | `/healthz`, `/readyz`, `/status` | Process liveness, database readiness, degraded checks, active adapters, worker state and configuration status. |
| GET | `/metrics`, `/metrics/slo` | Prometheus metrics for the platform and configured live SLO source. |
| GET/POST | `/incidents` | List incidents visible to this operator, or start an investigation as an SRE with `dataset_id`, optional timezone-qualified `as_of` and optional `reasoning_mode`. Compact datasets default to the hosted Investigator. Advanced and variant datasets default to rules and accept `hosted` for model-backed investigation. Select `agentic/scenario-R` to replay model guardrails against corrected Case A evidence. |
| GET | `/incidents/{uuid}` | Snapshot, impact, priority, evidence IDs, gaps, finding, admission, review, proposal and digest, controlled recovery, jobs and history. `investigation_mode` identifies the source. The advanced rules `diagnosis` appears after the worker publishes its result. Merchant scopes and linked incidents appear in `merchant_impact`, `merchant_investigations`, `linked_parent` and `investigation_scope`. |
| POST | `/incidents/{uuid}/attribution` | Named H1 review. Supply `decision` (confirm, correct, decline), `finding_revision` and `evidence_digest`. Decline requires a rationale. Correct requires a rationale and a complete, supported replacement in `correction`. |
| POST | `/incidents/{uuid}/actions` | Platform engineer releases a reviewed corrected Case A proposal to the opt-in controlled target with `plan_revision` and `plan_digest`. Queues one pull request. |
| POST | `/incidents/{uuid}/approvals` | Platform engineer approves H2 with `decision=approve`, `stage=merge`, `pr_id`, `repository`, `target`, `plan_revision`, `base_sha`, `head_sha` and `diff_digest`. The worker requires matching CI and conditionally merges the actual Git refs. |
| POST | `/incidents/{uuid}/verification` | On-call SRE acknowledges the independently measured verification using the displayed `verification_digest`. |
| POST | `/incidents/{uuid}/closure` | On-call SRE closes at H3 using the acknowledged `verification_digest`. The server rechecks the applied revision, hold and budget evidence. |
| GET | `/commands/{key}` | The original accepted command event, visible to its author while the session retains incident access. Returns `key`, `incident_id`, `command`, `event_seq`, `event_type`, `accepted_at` and an `effect_id` if the event assigned one. |
| GET/POST | `/operator` | Signed-in Django workspace for incident creation, H1 review, controlled Git recovery and measured closure forms. Sign in at `/operator/login`. |
| GET/POST | `/control/kill-switch` | Named SRE reads or changes the shared stop. Submit `active`, the observed `version` and a rationale. |
| GET/POST | `/incidents/{uuid}/takeover` | Same versioned control for a single incident. |
| POST | `/agent/fault-replay` | Starts the same audited Case R job as the incident picker, using a named SRE and idempotency key. |

The incident routes authenticate a named Django session (`cb_operator_session`). Send `X-CSRFToken` from the `cb_operator_csrf` cookie on JSON writes. Incident commands take an `Idempotency-Key` of up to 128 characters. First acceptance returns 202 and a receipt. An exact replay returns 200. A stale revision or conflicting key returns 409. Stop and takeover instead use the control's observed version. Access follows the server-side `sre`, `owner:<service>` and `platform` groups. The Django forms handle these values automatically.

Read a receipt on either replica after a lost response. If the same operator reused the key across routes or incidents, pass `incident_id` and `command` to disambiguate. Command filters are `start`, `review`, `release`, `h2`, `acknowledgment` and `closure`. The console can use `incident` and `route` with the command's HTTP route suffix. An ambiguous lookup returns 409 `ambiguous-receipt`. A key without a visible accepted event returns 404. Add `include_attempts=1` to inspect the duplicate and conflicting attempts recorded against the accepted event.

For rules investigations, the worker records `AWAITING_REVIEW` for a supported finding, `NEEDS_REVIEW` for an unresolved result, and `NO_INCIDENT` for a measured result within the objective. H1 confirmation or a supported correction queues deterministic planning. The saved diagnosis retains the original rules result alongside the named decision and evidence digest. A checked proposal records `PROPOSED` and stays within the rules workflow.

On a healthy-service run, a measured merchant breach opens a linked investigation when the merchant’s configured objective, minimum eligible volume and minimum coverage are satisfied. The parent’s `merchant_investigations[].incident_id` resolves through the same detail route. Authorized service operators can follow `linked_parent` back to the parent. Missing policies and insufficient measurements remain visible in `merchant_impact[].policy_status`.

The named `merchant:<service>:<merchant>` group grants read access to that merchant’s linked incidents. The merchant projection includes the window, policy result and scoped counters. Parent and sibling detail requests return 404. A merchant reader can check acceptance of their own prior command on a visible child by receipt key. Assigning an additional service-owner group grants full access only within that service. [Provision a merchant reader](../README.md#run-an-advanced-investigation)

On hosted Case K, a requested `rejections_by_flag_and_config` measurement records `observed` or `unavailable` in the `measurement_completed` history event, with its scope, cutoff and evidence IDs. The optional `AGENT_COHORT_FILE` is read at admission. The shipped sample identifies itself as `controlled-supplement`. [Case J and K walkthroughs](../README.md#run-an-advanced-investigation)

Advanced and variant runs accept the optional Boolean `reuse_prior_review` on `POST /incidents`, enabled by default. Once the Investigator finishes, `review_advice` records the operator’s review recommendation and any compatible source correction. The current citations resolve inside the current incident. Changing this setting leaves the evidence digest and underlying finding intact. Reviewed incidents expose a `post_incident_review` draft with measured impact, the human decision, known recovery observations, and open questions. [Correction replay and evaluation](learning.md)

Case R saves the bounded fault vectors and the digest from `reasoning.faults_file` with the incident. Worker restarts use those saved inputs. Each committed step records the vector ID, guard decisions and cursor. The first two equivalent proposals remain held in the simulation. The third triggers the repeat limit and escalates to `NEEDS_REVIEW`, with the remaining vector count recorded. The replay produces zero remediation effects.

For retryable hosted calls, the worker observes a valid `Retry-After` within the 120-second retry window and caps eligible jobs at three attempts. The higher-context Sol Investigator gets a single attempt. An inconclusive investigation can enter `NEEDS_REVIEW`. A provider outage can enter `DEGRADED` with its classified failure and manual-review outcome in history.

The controlled `recovery` projection includes the current `effect_id`, actual Git `pr` and `diff`, base/head `rehearsal`, H2 `grant`, `ci`, `merge`, `applied` revision, and measured `verification`, `acknowledgment` and `closure`. Recovery is enabled for hosted corrected Case A when configured. `verification.scopes` reports each required scope’s objective, counts and verdict. A measured post-apply breach freezes new evidence and reopens the same incident. Releasing the same ineffective action returns HTTP 409 with `ineffective-action`. A distinct replacement effect receives its own ID and requires a fresh H2 approval. Historical impact comes from the fixture and post-apply measurements come from the isolated synthetic workload.

## Response errors

| Status | `error` | When |
|---|---|---|
| 400 / 422 | `bad_request`, `invalid-field` | Invalid read input or command payload. |
| 401 / 403 | `authentication-required`, `forbidden` | Missing named session, insufficient role or CSRF rejection. Django's CSRF middleware may return an HTML response. |
| 404 | `unknown_dataset`, `unknown-dataset`, `not-found` | Missing dataset or a resource outside the operator's scope. |
| 409 | `time_bases_differ`, `stale-revision`, `idempotency-conflict`, `invalid-transition`, `verification-missing`, `automation-paused` | Time, state, revision, receipt, recovery or control conflict. |
| 503 | `configuration-unavailable`, `telemetry-unavailable` | A required configuration or signal is unavailable. |
| 503 | `dataset-unreadable` | The requested dataset file exists but cannot be parsed. Retry after the file is complete. |

The fixture reader rechecks its directory at `recheck_seconds` in `backend/config/ports.yaml`, one second by default. New requests discover added, updated and removed datasets. Existing incidents use their saved snapshots.

The `safety` projection includes the action and rollback target, ordered guard results with evidence and reasons, deciding guard, effective autonomy and policy values. It describes the evaluated action at the current snapshot. Controlled Git commands use their own authority, revision and effect checks. [Safety chain](safety-chain.md)

Flagged instructions in telemetry are data. The diagnosis includes a whole-word `excerpt` for each flagged passage under `attribution.untrusted_instructions`.

The `time_bases_differ` response from a dataset SLO endpoint reports `automatic_action_allowed: false`. With a last valid configuration available, the backend continues to serve it after rejecting a change. See `/status` for file-level detail and `/readyz` for degraded configuration status.

## Main console integration

The local mock API serves the full Next.js UI walkthrough from sample state. With `CHABAGAN_API_MODE=django`, the console uses the Django session and incident commands and reads real dataset projections. The Django workspace provides the detailed agent and lesson history. Mock-only screens with missing Django contracts surface as unavailable in Django mode. See the [main console README](../frontend/README.md) for both modes.
