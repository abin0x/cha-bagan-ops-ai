# CHA-BAGAN OPS AI — operator console (`frontend/`)

Next.js 16 App Router · React 19 · strict TypeScript · CSS Modules · Playwright. Fonts are bundled (`@fontsource`), there are no icon or chart libraries, and the UI works offline.

## Run it (workstation demo, no Python/Docker needed)

```console
cd frontend
npm ci
npm run dev              # mock API on :8000 (backend contracts, dummy data) + console on http://localhost:3000
```

`npm run dev` starts both processes (`scripts/dev.mjs`). To run them separately: `npm run dev:api` and `npm run dev:web`. For a production build: `npm run build && npm run start`.

The mock API (`mock-api/`) answers the same paths and shapes as the Django backend, from the fixture data in `mock-api/data/`. Switching to the real backend is a configuration change, not a code change: set `CHABAGAN_API_ORIGIN` (below).

### Against the Django backend (how judges run it)

Only the backend runs; `mock-api` does not. Paths the backend serves (diagnosis, SLO, per-service SLOs, services, observations, revisions, health) are read from it. Without `GET /session` the console runs read-only (the header says **Django API · read-only**) and opens on **Investigation**.

- **Investigation** (`/diagnosis`) reads one dataset as six stages: detect, impact, evidence, cause, the safety chain (rollback-target check and eight guards from `backend/config/safety.yaml`), and the proposal with the human checkpoints.
- **Overview** has no `GET /overview` on Django, so it says so and shows a **dataset triage** board built from one live diagnosis per dataset (`?set=corrected|original|advanced|variants|all`).
- **Incidents**: Django serves `/incidents` only to a named, signed-in operator. The console shows the 401 and points to the Django operator workspace (`/operator`), where H1 review, H2 approval and H3 closure run.
- Every other page says **Not available yet** with the path it needs; nothing is filled in from the stub.

```console
cd ..                    # repository root
docker compose up -d --build                     # backend: HAProxy on :8080 → api1, api2
cd frontend
CHABAGAN_API_ORIGIN=http://localhost:8080 npm run build   # the browser /api rewrite is fixed at build time
CHABAGAN_API_ORIGIN=http://localhost:8080 npm run start
```

Server-side reads follow `CHABAGAN_API_ORIGIN` at request time; the browser `/api` rewrite is fixed when building. Platform health shows which backend instance answered each probe.

To check this setup without Python or Docker, run the stub in backend-only mode: it answers only the paths Django serves and a Django-style 404 for the rest (`DEV_API_BACKEND_ONLY=1 DEV_API_PORT=8001 npm run dev:api`, then `CHABAGAN_API_ORIGIN=http://127.0.0.1:8001 npx next start -p 3001`). `npm run test:e2e` runs this setup too (`tests/e2e/backend-only.spec.ts`).

Open http://localhost:3000 and choose a demo role. The server creates the session, and you can switch roles from the header.

| Demo role | Can |
|---|---|
| On-call SRE | confirm/correct, take over, lower autonomy, stop agent, resume, close after verification |
| Platform engineer | edit plans, approve exact revision and merge diff, raise autonomy, kill switch |
| Service owner | confirm/correct and reject within the services their team owns in the dataset service directory |
| Engineering manager | read only |

Roles are shown by role only; no person names are used, so no persona can be mistaken for a commit author in the fixtures.

In this mode the header says **Demo API · simulated data**.

**Demo path (≈3 min):** Incidents → open the connection-pool incident (open evidence, confirm as SRE, approve as platform, approve merge, watch the hold, close as SRE) → the incident held at the human-recency and emergency guards → Replays → compare a healthy recovery with persistent retries.

## Checks

```console
npm run typecheck && npm run lint && npm run build
npm run test:e2e         # starts the stub (fast worker) and `next start`; 47 browser tests (stub and Django mode)
```

Stop any old servers on :3000 and :8000 first. Playwright reuses an existing server outside CI, and a server from an older build serves stale chunks.

## Ingress and modes

- **HAProxy topology (target):** build with `CHABAGAN_DEV_INGRESS=0` and extend `deploy/haproxy.cfg`. Pages go to Next.js; `/api/*` goes to the API replicas (prefix stripped once). Set `CHABAGAN_API_INTERNAL_ORIGIN` to the internal HAProxy address for Server Components.
- **Without HAProxy (default):** `next.config.ts` rewrites `/api/*` to `CHABAGAN_API_ORIGIN` (default `http://127.0.0.1:8000`). Rewrites are fixed at build time.
- **Fixture mode is explicit:** it means pointing the console at the dev stub. Every projection carries `source_profile`, shown on every screen. A failed live read shows *denied / missing / unavailable / invalid*; it never falls back to fixtures.

## Architecture

```text
frontend/
├─ src/
│  ├─ app/                     routes only (thin: read, then hand to a feature)
│  │  ├─ layout.tsx            document shell: fonts, theme, metadata
│  │  ├─ not-found.tsx
│  │  └─ (console)/            route group with the app shell
│  │     ├─ layout.tsx         sidebar, top bar, session, kill switch
│  │     ├─ loading.tsx        skeleton · error.tsx route error
│  │     └─ overview/ incidents/ diagnosis/ observations/ revisions/ audit/
│  │        services/ slo/ agent/ replays/ platform-health/
│  ├─ features/<domain>/       screens and their parts (incidents/workspace, slo, diagnosis, …)
│  ├─ components/
│  │  ├─ ui/                   design-system primitives: Page, Card, Icon, StatusTags, Dialog, Time
│  │  ├─ layout/               shell: NavLinks, CommandPalette (Ctrl/⌘ K), SessionControls, KillSwitch, ThemeToggle
│  │  ├─ charts/               TimeSeriesChart, ColumnChart, SegmentedBar, BarList, Sparkline, StatTile, ChartCard
│  │  ├─ feedback/             StateMessage (denied / missing / not served / invalid), AutoRefresh, page states
│  │  └─ filters/              DatasetPicker
│  ├─ config/                  site identity and navigation (one list feeds sidebar, breadcrumbs, palette)
│  ├─ lib/api/                 server reader, browser command client, contract types, validators
│  ├─ lib/format.ts            numbers and times (UTC stored, UTC+6 shown)
│  └─ styles/tokens.css        every colour, size and shadow; light and dark
├─ mock-api/                   development API on the backend contracts, with dummy data
├─ scripts/dev.mjs             one-command local run
└─ tests/e2e/                  Playwright, values read from the API, never hard-coded
```

Data flow: a route (server component) reads through `lib/api/server.ts`, which validates the response in `adapt.ts` and returns a typed result (`ok` or `denied / missing / not-served / unavailable / invalid`). The feature renders it; failures render through `StateMessage`, never with substitute data. Commands go through `lib/api/client.ts` with an idempotency key and CSRF token.

Key behaviours: server-rendered first view with `no-store` reads; one 5 s refresh loop that pauses when hidden, aborts overlaps and rejects older event sequences; deep-linkable `?evidence=`; stable idempotency key per intent with reconcile-on-lost-response; no optimistic "applied/closed"; plan drafts detect upstream revision changes; times stored UTC, shown UTC+6 deterministically.

## Suggested API and organiser data

The console follows [pset_final/docs/API.md](https://github.com/LotifurShabbir/pset_final/blob/main/docs/API.md); see [docs/API_MAPPING.md](docs/API_MAPPING.md). The dev stub serves it from the organiser fixtures (`mock-api/data/fixtures.json`, built from this repo with `node mock-api/tools/ingest.mjs ../backend`) and config files mirroring `starter/config/*.example.yaml`.

| Screen | What a judge can check |
|---|---|
| Services | Directory, owners, edge path gateway-edge → payments-api → {ledger, kyc, fx-rates-service}; off-path services |
| SLO & error budget | Indicator from stored observations; each exclusion counted with the indicator without it; two-window ladder; single-window burn beside it; change the objective → recompute |
| Observations | Requests, metrics, proxy logs, trace trees with MET-/LOG-/SPN- IDs |
| Revisions | Git, GitOps, k8s audit and feature-flag changes with author, emergency flag, old → new |
| Audit trail | Every decision; history by incident, plan, effect, SLO or AGENT |
| Agent & guardrails | Adapter (rules / llm / fault), autonomy per action, tools, budgets, scenario R fault replay |
| Incident workspace | attribution → plans → approvals → actions → verification → closure, with the four distinct 409s (approval-missing, human-change-recent, invalid-transition, verification-missing) |

## UI system

Design language: neutral graphite surfaces, one indigo accent for what is interactive or selected (focus, links, active page), and colour otherwise only for meaning (red impact or refusal, amber held, green passed, dashed grey unknown), always paired with text. Inter for interface text; IBM Plex Mono for identifiers and for numbers that are compared (metrics, IDs, values, codes). The largest page title is 22px; one headline number per screen at most. No decorative gradients; the only hatching marks data gaps.

- Tokens: `src/styles/tokens.css` (colour, type scale, 4px spacing, radii, shadows; light and dark).
- Global primitives in `src/app/globals.css`: `.btn` (`-primary`, `-danger`, `-quiet`, `-sm`), `.tag` (`-red`, `-amber`, `-green`, `-info`, `-unknown`, `-neutral`), `.dot`, `.callout`, `.panel`, `.table`, `.input`/`.select`/`.textarea`, `.skeleton`, `.data` (mono tabular numbers).
- Components: `PageHeader`, `Card`, `Metric`, `Diff` (`components/ui/Page.tsx`), `ReadFailure`/`EmptyState` (`components/feedback`), charts (`components/charts`).
- The header always names the data source: **Demo API · simulated data** or **Django API · read-only**.
- App shell: dark sidebar with workspace and environment, search and jump (Ctrl/⌘ K), a top bar with breadcrumbs, live indicator, theme toggle (light / dark / system, kept in the `cb_theme` cookie so the first paint is correct), kill switch and a user menu to switch demo role.
- Page states: skeleton while loading, a route error card that confirms no command was sent, and a 404 page.
- Every colour is a token in `src/styles/tokens.css`. Dark mode uses its own selected steps.
- `/overview` (`GET /overview?range=1h|6h|24h|72h&service=`): payment success hero, incident KPIs, error-rate and request-volume charts, lifecycle split, cause classes, guard outcomes, per-service error budget, and the decision queue. Traffic and error series are **simulated** and are labelled that way in every figure. Incident-derived figures come from the incident projections.
- Charts: one axis, 2px lines, gaps hatched (never interpolated), crosshair tooltip, keyboard reading (←/→), and a table view for every chart.

## Known integration gaps (honest status)

- **The Django backend (`../backend`) serves** `/services`, `/slo`, `/observations`, `/revisions`, `/api/datasets…` (SLO, per-service SLOs, diagnosis with the `safety` block) and `/healthz`, `/readyz`, `/status`. It also serves `/incidents…`, but only to a named operator signed in to the Django workspace (`cb_operator_session`); this console does not hold that session, so it shows the 401 with a hand-off to `/operator` instead of incident data. Paths Django does not serve (`/overview`, `/history`, `/agent`, `/replays`…) answer 404 and the console shows them as *not available yet*, never as stub data. With `DEV_API_BACKEND_ONLY=1` the stub answers the same way, including the 401 on `/incidents`.
- **The stub computes no safety chain.** Its diagnosis has no `safety` block, and Investigation says so; the chain is shown only from Django.
- **No OpenAPI schema yet**, so DTOs are hand-written in `types.ts` with structural validation in `adapt.ts`.
- **`mock-api/` is for development only.** It does not run in front of judges. Its incident numbers shift with `DEV_API_INCIDENT_BASE` (Playwright picks a random base each run), so neither the UI nor the tests can depend on a particular id.
- **Live checks are not exercised:** HAProxy, two Django API replicas, PostgreSQL, the Collector, Prometheus/Loki/Tempo and the hosted model. Platform health reports them as *unknown*, not healthy. The browser → HAProxy → Django → event → projection pass and the API-failover browser test still need the Compose stack.
