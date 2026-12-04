# Console ↔ API contract

The console implements the **suggested API** in [pset_final/docs/API.md](https://github.com/LotifurShabbir/pset_final/blob/main/docs/API.md) (statement Sections 11-12). Browsers call `/api/<route>`; Server Components call `CHABAGAN_API_INTERNAL_ORIGIN/<route>` and forward only the `cb_session` cookie. View models are in `src/lib/api/types.ts`; `src/lib/api/client.ts` (`COMMAND_ROUTES`) is the only place that maps an operator intent to a route.

## Suggested API

| Method | Path | Console screen | Body (beyond `rationale`, `idempotency_key`) |
|---|---|---|---|
| GET | `/services` | Services | — |
| GET / PUT | `/slo` | SLO & error budget | PUT: `objective`, `window_days`, `exclusions{id:bool}` (platform engineer) |
| GET | `/observations?scenario=` | Observations | — |
| GET | `/incidents` · `/incidents/{id}` | Incidents, incident workspace | — |
| POST | `/incidents/{id}/attribution` | Diagnosis panel | `decision: confirm \| correct (candidate_id) \| decline (missing_evidence)` |
| PATCH | `/incidents/{id}` | Decision panel controls | `op: severity (severity) \| review \| takeover \| autonomy (level) \| stop-agent \| resume-planning \| reopen` |
| POST | `/incidents/{id}/plans` | Edit plan | `base_revision`, `arguments` |
| POST | `/incidents/{id}/approvals` | Approve / reject / escalate / approve merge | `decision: approve (stage plan: plan_revision, digest; stage merge: digest) \| reject \| escalate` |
| POST | `/incidents/{id}/actions` | Execute approved action | `plan_id`, `action`, `target` — idempotent on replay |
| POST | `/incidents/{id}/verification` | Recovery verification | `outcome: verified \| return-to-planning` |
| POST | `/incidents/{id}/closure` | Close verified incident | `budget_consumed` — refuses without a recorded verification |
| GET | `/revisions?repository=&object=` | Revisions | — |
| GET | `/history` · `/history/{entity_id}` | Audit trail | entity: incident, `PLAN-…`, `EFF-…`, event ID, `SLO`, `AGENT` |
| GET / PUT | `/agent` | Agent & guardrails | PUT: `adapter`, `default_level`, `per_action{action:level}` (platform engineer) |
| POST | `/agent/fault-replay` | Agent & guardrails | Replays `fixtures/agentic/llm-faults.json` through the guardrail layers |

Platform extras: `/session/demo`, `/session`, `/control/kill-switch`, `/overview`, `/platform-health`, `/replays…`, `/commands/{key}?incident=&route=` (reconcile a lost response), `/healthz`, `/readyz`.

## Errors

Body: `{ "error": "<CODE>", "message": "…", "detail": "<what the caller can act on>", …context }`.
Validation order: field presence and type → identifier resolution → idempotency → authorisation and approval → state preconditions.

| Situation | Status | `error` | Context |
|---|---|---|---|
| Missing or invalid field | 400 / 422 | `invalid-json`, `invalid-field` | `field` |
| Unknown incident, candidate, plan, scenario | 404 | `not-found` | `field` |
| Caller not permitted | 403 | `forbidden` | `required` |
| Approval not granted | 409 | `approval-missing` | `approver_role`, `prior_state`, `human_change` |
| Target changed by a human too recently | 409 | `human-change-recent` | `human_change`, `prior_state` |
| Invalid transition | 409 | `invalid-transition` | `current_status` |
| Closure with no recorded verification | 409 | `verification-missing` | `current_status`, `hold` |
| Other refusals | 409 | `recovery-not-observed`, `controller-conflict`, `kill-switch`, `stale-revision`, `idempotency-conflict` | — |
| Replay of an applied idempotent action | 200 | — | `replayed: true`, original `effect_id`; `action.replayed` written to history |

The UI shows each 409 with its own title and context (`OutcomeMessage` in `ActionForm.tsx`).

## Data

`mock-api/data/fixtures.json` is generated from the organiser fixtures by `node mock-api/tools/ingest.mjs <pset_final>` (corrected A-H aggregated to 30 s buckets, advanced I-Q change events, scenario R model faults). `mock-api/config/slo.json` and `agent.json` mirror `starter/config/*.example.yaml`.
