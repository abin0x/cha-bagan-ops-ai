# CHA-BAGAN OPS AI

An operator console for Kolapata Pay. Open the incident queue to review payment impact, inspect the evidence behind a finding, and see what the operator can do next. The recovery comparison pairs a healthy hold with an incident whose intended Git revision applied while retries stayed elevated.

## Start the console

Use Node `24.12.0` and npm `11.6.2` from `apps/web/`. The app bundles Inter and its icons locally.

```sh
npm ci
npm run dev
```

Open [the fixture queue](http://localhost:3000/incidents?mode=fixture) or visit `/incidents` and select **Open fixture demo**. The default mode reads from FastAPI. **Switch to live** exits fixture mode. Direct links carry `mode=fixture` and the selected evidence or replay identifier.

| Destination | Demo entry |
| --- | --- |
| Cohort split | `/incidents/B?mode=fixture` |
| Diagnosis at its saved Git query | `/incidents/A?mode=fixture&evidence=a-diff` |
| Millisecond timeout revert held by human recency | `/incidents/F?mode=fixture` |
| Aligned recovery verdicts | `/replays/compare?mode=fixture&left=healthy&right=m` |
| Missing official input | `/replays/official-b?mode=fixture` |
| Commander and dependencies | `/platform-health?mode=fixture` |

## Production build and browser acceptance

Build with the API stopped. For the acceptance harness, use Python 3.12 or later and create a virtual environment in `apps/web/`. On Windows, replace `.venv/bin/python` with `.venv/Scripts/python.exe`. Set `CHA_TEST_PYTHON` if Python lives elsewhere. On Linux or macOS, install Playwright Chromium. The Windows configuration uses the installed Chrome channel.

```sh
python -m venv .venv
.venv/bin/python -m pip install -r infra/test-api/requirements.txt
npx playwright install chromium
npm run typecheck
npm run lint
npm run build
npm run test:e2e
```

The harness builds no runtime assets. It starts the existing production build, two local FastAPI replicas and shared SQLite storage under `.test-adapter/`. Set `CHA_TEST_HAPROXY=haproxy` to run the same browser suite with the provided HAProxy configuration. The default portable ingress implements the same path split for systems without HAProxy. The failover test stops the primary harness replica, looks up the stored receipt through the survivor and reloads the incident.

See [acceptance results](ACCEPTANCE.md) for the fixture, live test-adapter and blocked checks.

For an interactive run, start the harness with `node scripts/serve-acceptance.mjs` and open [the operator queue](http://127.0.0.1:8910/incidents). Select **Open test session** to have FastAPI issue the demo session. Each harness start resets its own SQLite store. The role selector appears only when the acceptance harness enables `CHA_ENABLE_TEST_SESSIONS`.

| Seeded role | Operator | Scope and behavior |
| --- | --- | --- |
| SRE | Farzana Noor | Investigate, decide, manage plans and close a verified incident when permitted |
| Platform engineer | Tahmid Islam | Scoped plan and Git review capabilities when permitted |
| Service owner | Nayma Rahman | Cases A, B, K and N in the adapter. Confirm or correct findings |
| Engineering manager | Rafi Hasan | Read access to impact, budgets and recorded history |

For a named decision in the demo, open the SRE session, visit `/incidents/A?evidence=a-diff`, inspect the evidence and close its drawer. Submit **Confirm attribution** with a rationale. Reload and inspect the recorded actor. Return to the fixture comparison to review the completed historical outcomes. R records the idempotency guard, the original effect ID and the bounded stop.

## Ingress and API mapping

Run `npm run start` with `INTERNAL_API_ORIGIN` pointing to the private HTTP API address through HAProxy, for example `http://127.0.0.1:8910/api`. The example binds to loopback on port `8910`, directs page and `/_next/` requests to port `8913`, and strips `/api` once before sending API requests to ports `8911` and `8912`. Stateless Next.js may read either FastAPI replica. The production FastAPI deployment should use the shared PostgreSQL and worker architecture in the brief.

FastAPI needs to establish the `chabagan_session` cookie at path `/` so both page and `/api` reads receive it. `SESSION_COOKIE_NAME` selects a different existing backend cookie. The server reader forwards that cookie only, disables shared caching and times out unavailable reads. Browser commands use the same origin and send the current projection’s CSRF token, the expected event sequence, the plan revision, action scope and exact arguments. They keep an idempotency key through reconciliation.

| Browser path | FastAPI route | Mapping |
| --- | --- | --- |
| `/incidents` | `GET /incidents` | Queue projection with source, clock and incident summaries |
| `/incidents/[incidentId]` | `GET /incidents/{incident_id}` | Combined incident, capabilities, impact, findings, plan, verification and history |
| `/api/incidents/{id}/commands` | `POST /incidents/{incident_id}/commands` | Submit one reviewed intent. The response identifies a stored command |
| `/api/incidents/{id}/commands/{key}` | `GET /incidents/{incident_id}/commands/{key}` | Authorized lookup of the same operator’s command receipt |
| `/replays` | `GET /replays` | Read-only run index, trajectory, observations and evidence. The acceptance adapter reports this live projection unavailable |
| `/platform-health` | `GET /health` | Operational checks and alert transitions. The acceptance adapter measures its own FastAPI/store readiness |
| `/api/readyz` | `GET /readyz` | Local adapter readiness for ingress health checks |

`src/lib/api` contains the request boundary and checked TypeScript DTOs. With the acceptance server running, `npm run test:contract` checks the published OpenAPI command schema and projection shapes. The same check accepts an OpenAPI JSON file or URL as an argument. `src/lib/fixtures` and replay/health fixture readers produce isolated, team-generated projections. Every explicit fixture route is read-only.

## Integration gaps

- The checkout arrived without the corrected guide, official replay payloads, production API schema, session implementation, worker, PostgreSQL database or telemetry backends. The contract and seeded roles define the local adapter boundary. An actual FastAPI deployment may require mapping its existing DTOs in `src/lib/api`.
- The local adapter stores a decision and receipt transactionally. Actions that need a Git or controller observation remain pending. Historical fixtures supply separately labelled merge, CI, attempted revision, applied revision and recovery observations.
- Live replay data, trace/metric/log source links, LLM operation, production audit events, and alert transitions require the corresponding backend projections. Fixture modes show observations and evidence scoped to each recorded sample.
- Official corrected A–R cases show a blocker with their missing input and clock metadata. The team-generated cases are derived from the brief. Legacy inputs were absent.
