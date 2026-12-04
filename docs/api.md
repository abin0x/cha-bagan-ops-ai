# Backend API: what exists, what is planned, where the console differs

The backend follows the suggested API in the challenge statement (Section 11) and its error rules (Section 12). The console in `frontend/` follows the same list; its view of the contract is `frontend/docs/API_MAPPING.md` and `frontend/src/lib/api/types.ts`.

Base: `http://localhost:8080` (HAProxy in front of two API instances). Times are ISO 8601 with an offset. Every figure is computed on the server.

## Paths

Two groups of paths, both served by the same backend:

- **Dataset paths, `/api/datasets/…`.** These exist now and stay as they are. The console's SLO page already reads them.
- **Contract paths, `/services`, `/slo`, `/incidents/…` and the rest of Section 11.** These are added phase by phase, at the root, with no `/api` prefix. The existing SLO endpoints are kept, not moved; `GET /slo` is added beside them and returns the same figures.

## Exists now

| Method | Path | Returns |
|---|---|---|
| GET | `/api/datasets` | `{datasets: [id], clock}`. The catalog includes compact `original/<name>` and `corrected/<name>` datasets and time-series `advanced/<name>` and `variants/<name>` datasets. |
| GET | `/api/datasets/<set>/<name>/slo` | Indicator, exclusions (removed count and the rate without each rule), four-tier ladder with both long-window readings, alert route (`page`, `ticket`, `none`), per-minute timeline, time base. `?objective=0.99` and `?as_of=<time>` re-evaluate the stored telemetry |
| GET | `/api/datasets/<set>/<name>/services` | One entry per service in the dataset directory: `basis` (`edge_requests`, `no_edge_observations`, `internal_metrics_only`), its SLO report or `null`, and the internal metric series that name it |
| GET | `/api/datasets/<set>/<name>/diagnosis` | Severity with reasons, alert route, attribution (cause, mechanisms, amplifiers, ruled-out changes, evidence ids, gaps, question, blast radius, prior remediation, rollback-target check), the three amplification numbers, and the Reasoning adapter's proposal with the output check. Nothing is executed |
| GET | `/services?dataset=<id>` | Contract path: directory, owner, edge-path membership, emergency pattern |
| GET | `/revisions?dataset=<id>&object=<Kind/name>` | Contract path: configuration revisions with author, message, commit, merge and sync times. Errors: 400 `invalid-field`, 404 `not-found` |
| GET | `/slo` | Contract path: objective, window, exclusion rules, ladder with the action per tier, `page_threshold`. With `?dataset=<id>` the evaluation is included; `?objective=` evaluates under another objective |
| GET | `/observations?dataset=<id>` | Contract path: request counts by route, service and outcome (with retry, canary and shed counts), metric series, log lines, spans |
| GET | `/` | The SLO report as a plain page. Fallback only; the console is the operator UI |
| GET | `/healthz`, `/readyz`, `/status` | Liveness; readiness (503 only when the database is unreachable, other problems under `degraded`); adapters in use |
| GET/POST | `/incidents` | List incidents visible to this operator, or start an investigation as an SRE with a fixture `dataset_id` and optional timezone-qualified `as_of`. Compact datasets use the hosted Investigator. Advanced and variant datasets use a rules diagnosis frozen at the selected cutoff. |
| GET | `/incidents/{uuid}` | Snapshot, impact, priority, evidence IDs, gaps, finding, review, proposal and proposal digest, controlled recovery, jobs and event history. `investigation_mode` identifies the source. The advanced `diagnosis` appears after the worker publishes its validated result. |
| POST | `/incidents/{uuid}/attribution` | Named H1 review. Supply `decision` (confirm, correct, decline), `finding_revision` and `evidence_digest`. Decline requires a rationale. Correct requires a rationale and a complete, supported replacement in `correction`. |
| POST | `/incidents/{uuid}/actions` | Platform engineer releases a reviewed corrected Case A proposal to the opt-in controlled target with `plan_revision` and `plan_digest`. Queues one pull request. |
| POST | `/incidents/{uuid}/approvals` | Platform engineer approves H2 with `decision=approve`, `stage=merge`, `pr_id`, `repository`, `target`, `plan_revision`, `base_sha`, `head_sha` and `diff_digest`. The worker requires matching CI and conditionally merges the actual Git refs. |
| POST | `/incidents/{uuid}/verification` | On-call SRE acknowledges the independently measured verification using the displayed `verification_digest`. |
| POST | `/incidents/{uuid}/closure` | On-call SRE closes at H3 using the acknowledged `verification_digest`. The server rechecks the applied revision, hold and budget evidence. |
| GET | `/operator` | Django sign-in, incident list, H1 review, controlled Git recovery and measured closure forms. |

The incident routes authenticate a named Django session (`cb_operator_session`). JSON writes use the `cb_operator_csrf` cookie with `X-CSRFToken` and an `Idempotency-Key`. First acceptance returns 202 and a receipt, replay returns 200, and a stale revision or conflicting key returns 409. Access follows the server-side `sre`, `owner:<service>` and `platform` groups. The browser forms handle these values automatically.

For rules investigations, the worker records `AWAITING_REVIEW` for a supported finding, `NEEDS_REVIEW` for an unresolved result, and `NO_INCIDENT` for a measured result within the objective. H1 confirmation or a supported correction records `REVIEWED` and completes the advanced workflow. The saved diagnosis retains the original rules result alongside the named decision and evidence digest.

The controlled `recovery` projection includes the stable `effect_id`, actual Git `pr` and `diff`, H2 `grant`, `ci`, `merge`, `applied` revision, and the measured `verification`, `acknowledgment` and `closure`. Recovery is enabled for corrected Case A when configured. Historical impact comes from the fixture and post-apply measurements come from the isolated synthetic workload.

Errors on these paths today:

| Status | `error` | When |
|---|---|---|
| 400 | `bad_request` | `objective` not in (0, 1], or `as_of` not a time inside the window |
| 404 | `unknown_dataset` | No such dataset. An unknown id is never replaced by a valid one |
| 409 | `time_bases_differ` | The platform clock and the telemetry are more than the allowed skew apart. Body carries `automatic_action_allowed: false` |

## Planned

| Phase | Method and path | Notes |
|---|---|---|
| 4 | Extend incident detail and add `PATCH /incidents/{id}` | Additional blast-radius reporting, severity change and takeover |
| 4 | `GET /history`, `GET /history/{entity_id}` | The append-only event stream |
| 5 | `POST /incidents/{id}/plans`, extend `/approvals` | Plan from the recovery ladder, additional guard results, rejection and escalation |
| 6 | Extend `/actions`, `/verification` and `/closure` | Support additional recovery targets and action kinds |
| 6 | `GET /commands/{key}` | Outcome of an earlier command, for a lost response |
| 7 | `GET /session`, `POST /session/demo`, `POST /control/kill-switch`, `GET /overview`, `GET /platform-health` | Role switch, kill switch, console landing data |
| 8 | `GET/PUT /agent`, `POST /agent/fault-replay` | Built by the agent work stream on top of the Reasoning port |
| 9 | `PUT /slo`, `GET /replays…` | Recorded SLO change; replay runs |

Until a contract path exists it returns 404. The console must show that as unavailable, never fall back to its own stub data.

## Errors on the contract paths

Body: `{"error": "<code>", "message": "…", "detail": "…", …context}`. Validation order: field presence and type, identifier resolution, idempotency, authorisation and approval, state.

The backend uses the console's codes. The statement's table has **four** different 409 rows, each with its own code:

| Status | `error` | Context fields |
|---|---|---|
| 400 / 422 | `invalid-json`, `invalid-field` | `field` |
| 404 | `not-found` | `field` |
| 403 | `forbidden` | `required` |
| 409 | `approval-missing` | `approver_role`, `prior_state` |
| 409 | `invalid-transition` | `current_status` |
| 409 | `human-change-recent` | `human_change` (principal, time, age), `prior_state` |
| 409 | `verification-missing` | `current_status` |
| 409 | `controller-conflict`, `kill-switch`, `stale-revision`, `idempotency-conflict`, `time-bases-differ` | per code |
| 200 | (replay of an applied action) | `replayed: true`, the original `effect_id` |
| 503 | `source-unavailable` | which source; the input is preserved |

A request refused for more than one reason carries every reason in `reasons: [{error, …}]`; `error` is the first by validation order. A refused request is not stored under its idempotency key, so the same key succeeds once the reason is gone.

## Where the console's contract differs from what the backend returns

| # | Console | Backend | Who changes |
|---|---|---|---|
| 1 | README says "the three distinct 409s" | Four named 409 cases, as in the console's own `API_MAPPING.md` table | Console README wording |
| 2 | Files and stub speak of FastAPI | The backend is Django with Django REST Framework | Console wording |
| 3 | Browser calls `/api/<route>` and expects the prefix stripped once | Contract paths live at the root; dataset paths keep their own `/api/datasets` prefix | Routing is settled when HAProxy gets the console (Phase 7) |
| 4 | `?scenario=A` and `ScenarioRef {id, title, reading}`; `SloView.scenario.corrections` | Datasets are addressed by id (`corrected/scenario-A`). Scenario letter, title, reading and correction notes are answer hints and are dropped where a fixture is read; the backend will not return them | Console: use `dataset_id`; drop those fields |
| 5 | `SourceProfile`: `official-corrected`, `legacy`, `team-generated`, `live` | Datasets come in sets named after their folder (`original`, `corrected`); a field `source` will say `fixture` or `live` | Console maps the set name |
| 6 | `BurnTier.disposition`: `firing`, `clear`, `short-only`, `low-traffic`, `insufficient-history` | Tier `state`: `firing`, `quiet`, `no_data`, `undefined`, with both window burns and the coverage, so `short-only` can be derived from the two numbers | Console maps |
| 7 | `BurnTier.comparator` fixed to `">="` | `comparison` comes from configuration and may be `">"` | Console type |
| 8 | `BurnTier.route`: `page` or `ticket` per tier | Tier `action` (`page`, `ticket`) plus one `alert.route` for the whole ladder (`page`, `ticket`, `none`) | None; both present |
| 9 | `Exclusion.rate_without {numerator, denominator}` | `without {valid, errors, error_rate, burn}` | Console maps |
| 10 | `SloView.amplification {attempts, attempt_errors, user_requests, factor, internal_error_rate}`: one factor | Three separate numbers: failed-attempt rate, attempts per failed request, load amplification, each with the counters it came from | Console shows three |
| 11 | `Impact.distinct_users.count` | Always `null`: the telemetry has no user identifier. Request counts are given instead | None |
| 12 | `Impact.budget.remaining_fraction`, `SloView.budget` over 30 days | Not returned from five minutes of data; the coverage and the assumption are returned instead | Console shows unknown |
| 13 | `Findings.proposal.source`: `model`, `rules`, `none` | The Reasoning adapter name: `rules`, `fault`, later `llm`, plus `degraded` text when a model is configured but not available | Console maps `llm` to `model` |
| 14 | No probability field (good) | None is returned. Confidence is a class (`established`, `probable`, `possible`, `unknown`) with the evidence behind it | Console may show the class |
| 15 | `Revision.scenarios` | Not returned (answer hint). `dataset_id` is | Console |
| 16 | Demo actors with fixed names | Roles only; see the note to the console owner | Console |

## Not part of this stack

`frontend/dev-api` is a stand-in the console uses when no backend is running. Nothing in `docker-compose.yml`, the backend or its tests reads from it or calls it.
