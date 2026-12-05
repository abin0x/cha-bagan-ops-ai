# CHA-BAGAN OPS AI architecture

The backend runs two Django replicas behind HAProxy. Both replicas use PostgreSQL for signed-in sessions, incidents, jobs, events and command receipts. A separate worker reads bounded evidence, runs reasoning jobs and admits the configured recovery steps. The optional recovery controller records the applied Git revision and produces synthetic payment observations for Case A. [Compose topology](../../docker-compose.yml) · [Backend API](../api.md)

The main Next.js console runs separately and supports Django data and named incident commands in Django mode. Its mock API supports a local walkthrough. The Django operator workspace exposes the detailed trajectory, lesson history and recovery controls. The standalone fixture console in `apps/web/` renders read-only sample projections through its own Next.js server. [Main console](../../frontend/README.md) · [Fixture console](../../apps/web/README.md)

```mermaid
flowchart LR
    User["Operator browser"] --> Proxy["HAProxy"]
    User --> Console["Next.js console"]
    Console --> Proxy
    Proxy --> Api["Two Django replicas"]
    Api --> Db[("PostgreSQL 16 and pgvector")]
    Worker["Reasoning and recovery worker"] <--> Db
    Worker --> Evidence["Fixtures and optional live signals"]
    Worker --> Provider["OpenAI Responses API for hosted jobs"]
    Worker --> Lookup["Scoped full-text and exact cosine retrieval"]
    Lookup --> Db
    Embed["Local MiniLM embedding worker"] <--> Db
    Worker --> Git["Isolated Case A Git target"]
    Db -->|active recovery targets| Controller["Case A recovery controller"]
    Git -->|merged revision| Controller
    Controller --> Observations["Applied revision and synthetic payment observations"]
    Observations -->|independent verification| Worker
```

Fixture evidence is bounded by the selected cutoff. Luna sends a supported finding directly to the Sol Planner. If Luna is stuck, Sol investigates once with more context. H1 diagnostic help opens if that attempt is also inconclusive. A platform engineer approves the exact Git change at H2. Closing at H3 requires five covered, healthy one-minute windows and a named acknowledgment. [Local setup and walkthroughs](../../README.md) · [Lesson retrieval and promotion](../lesson-retrieval.md)

```mermaid
flowchart TD
    L["Luna investigates current evidence"] -->|supported finding| P["Sol plans a recovery"]
    L -->|inconclusive| S["Sol investigates once with prior evidence and any requested measurement"]
    S -->|supported finding| P
    S -->|still inconclusive| H["Named operator supplies diagnostic help"]
    H -->|admitted finding| P
    P -->|authorized plan release| R["Controlled Git rehearsal against a no-change baseline"]
    R --> H2["H2 approves the exact change"]
    H2 --> V["Observe application and verify service and scoped merchant outcomes"]
    V -->|healthy covered hold| H3["Named acknowledgment and H3 closure"]
    V -->|applied but still unhealthy| B["Record failed effect and block an equivalent change"]
    B --> L
```

Both agent roles look up approved procedures against a frozen knowledge cutoff. The incident timeline records the versions retrieved and the versions delivered on the model request. Its scorecard counts distinct verified recoveries and includes token use from failed attempts.

## Original implementation plan

The rest of this document and the linked design notes describe the implementation plan as drafted against baseline `732e97f55537`. The plan contains proposed endpoints, operating policies and acceptance cases. Use the current setup and API contract above when running this release.

**Original design.** Use the existing Next.js console, Django REST Framework, PostgreSQL, HAProxy, two API replicas and one separately restartable Python worker. The worker runs two roles through the **OpenAI Responses API**. The Investigator explains payment failures using evidence. The Recovery Planner turns a reviewed finding into a proposed change. Django admits named decisions, the executor applies authorized changes and the SLO engine measures recovery.

**First milestone:** corrected A → actual payment counts → cited Investigator finding → named H1 review → Recovery Planner proposal readable through either API replica. **First complete recovery:** a separately identified, execution-enabled Git exercise through H2, observed sync, a healthy hold and H3. Corrected A supplies the diagnosis evidence; the controlled exercise supplies post-change observations.

| Read next | Decision it supports |
|---|---|
| [Agent contracts and OpenAI integration](agents.md) | What can leave the worker, which tools each role can request, how budgets and provider failures are handled |
| [Lifecycle statuses and running phases](lifecycle.md) | How each running state maps to one of the ten statuses, which moves the table allows, what stays in the adapter |
| [Commands, persistence and recovery](commands-and-recovery.md) | Which API admits each decision, what is committed, when the worker may write, and how it recovers after interruption |
| [Delivery plan and acceptance](delivery.md) | Work order, ownership, dependencies, release evidence for R1–R17 and cases A–R |
| [Phase 3 implementation plan](phase-3.md) | Intended telemetry, guarded execution, interruption checks and case coverage |
| [Architecture field guide renderer](render_visual_guide.py) | Generates a PDF guide and an operator workflow image from the original design using Python, ReportLab and pypdfium2 |

### What existed at the baseline and what the plan proposed

| Area | Present in this checkout | Planned change |
|---|---|---|
| Operator UI | Incident queue/workspace, evidence drawer, plan review, verification, agent and replay views. The Node development API supplies incident progression and sessions in memory. Dataset SLOs and health can read Django. | Keep these screens. Point live traffic to Django projections. Show current task, priority reason, reviewer, blocked reason, source profile, evidence cutoff, applied revision and recovery window. Recorded fixture runs stay read-only. [API readers](../../frontend/src/lib/api/server.ts) · [Incident workspace](../../frontend/src/features/incidents/workspace/IncidentWorkspace.tsx) |
| Incident backend | Django serves dataset, per-service SLO, health and status reads. The PostgreSQL audit store supports optimistic appends. | Add persisted runs, findings, authorization, jobs, effects and read projections. Session and CSRF support precede the first H1 write. [Routes](../../backend/entrypoints/api/urls.py) · [Event store](../../backend/adapters/persistence/event_store.py) |
| Signals and calculations | The compact adapter discovers 16 original/corrected A–H datasets. The SLO engine computes request exclusions, burn rates and timelines. Advanced scenarios and fault data are bundled. | Enforce point-in-time evidence, version the coverage policy, then add advanced fixture and live adapters. [Fixture reader](../../backend/adapters/fixtures/part1.py) · [SLO engine](../../backend/core/slo/engine.py) |
| Agent runtime | The reasoning and remediation interfaces exist. The worker currently publishes a heartbeat. The example environment declares `OPENAI_API_KEY` and `OPENAI_MODEL`. | Add a configurable OpenAI adapter, role-specific schemas and tool permissions, a bounded scheduler and durable handoffs. A key alone does not activate a running agent. [Reasoning interface](../../backend/core/ports/reasoning.py) · [Worker loop](../../backend/entrypoints/worker/management/commands/run_worker.py) |
| Deployment and external effects | Compose declares PostgreSQL, migrations, two Django APIs, worker and HAProxy. Today ingress forwards to Django. | Add the Next.js service and route split, worker-only provider secret, a controlled PR/CI/controller environment and, for full coverage, Collector, Prometheus, Loki, Tempo and a notification receiver. [Compose](../../docker-compose.yml) · [HAProxy](../../deploy/haproxy.cfg) |

## Target deployment

```mermaid
flowchart TB
    B["Operator browser"] --> H["HAProxy :8080"]
    H -->|"Pages and assets"| N["Next.js console :3000"]
    H -->|"Dataset and operator API traffic"| D["Django / DRF · api1 and api2"]
    N -->|"Server-rendered reads through a balanced API upstream"| D
    D -->|"Session, scoped command, receipt and projection"| P[("PostgreSQL")]
    subgraph W["One independently restartable Python worker"]
        S["Lease and schedule jobs"]
        A["Investigator and Recovery Planner"]
        E["Policy checks, effects and reconciliation"]
        V["SLO calculation and timed verification"]
        S --> A
        S --> E
        S --> V
    end
    P <-->|"Jobs, evidence snapshots, decisions and outcomes"| S
    A <-->|"Minimized evidence, typed requests and proposals"| O["OpenAI Responses API · external"]
    F["Fixture or live query adapters"] --> A
    F --> V
    T["Collector → Prometheus, Loki, Tempo"] --> F
    X["Git, controller, audit and flag change feeds"] --> F
    E <-->|"Effect ID, CI, merge, applied revision"| G["Team-controlled Git / CI / controller"]
    V -->|"Covered alert transitions"| Q["Notification outbox and receiver"]
```

**Routing.** HAProxy stays at host port 8080. The existing Django containers listen on 8000 and are exposed individually on 8001/8002 for diagnostics. In the target deployment, split pages and assets to Next.js, keep `/api/datasets` and its children intact for Django, and strip one browser `/api` prefix on incident, session and control routes. Keep `/readyz`, `/healthz` and `/status` on the existing Django path. For server-rendered views, give Next.js an internal **balanced API-only** origin so a root-path `/incidents` API read cannot loop back to the page of the same name. Exercise both SSR and browser commands through the real routing configuration. [Current routing contract](../api.md) · [Browser command mapping](../../frontend/docs/API_MAPPING.md)

**Credential boundary.** The worker's reasoning adapter makes server-side HTTPS calls. Inject the project key only into that worker. The current shared Compose app environment is inherited by both API replicas, migration and worker, so separating that secret is prerequisite to the first live call. Keep the model ID deploy-configurable. Record the evaluated model and schema version with each run. The command handler owns authorization, and the executor alone uses scoped Git credentials. [Hosted provider contract](agents.md)

## Incident workflow

```mermaid
flowchart TD
    M["00 Monitoring · collect signals"] --> I["01 Impact · count eligible payment failures"]
    I --> T["02 Triage · Investigator proposes scope and owner"]
    T --> F["03 Evidence · Investigator cites cause, alternative and gaps"]
    F --> H1{"H1 · On-call SRE or scoped service owner reviews the finding"}
    H1 -->|"A decisive fact is missing"| F
    H1 -->|"Confirmed or corrected revision; recompute urgency"| P["04 Plan · Recovery Planner proposes change and recovery check"]
    P -.->|"Evidence challenges the cause"| F
    P --> PR["05 Approval · scoped plan authorization and PR opening"]
    PR --> H2{"H2 · Platform engineer reviews actual PR base, head and diff"}
    H2 -->|"Reject or edit"| P
    H2 -->|"Current grant, matching CI and guards"| A["06 Apply · worker merges and observes controller sync"]
    A -->|"Intended revision applied"| V["07 Verify · SLO engine measures the original symptom"]
    V -->|"Current cause, distinct action required"| P
    V -->|"Diagnosis no longer explains failure"| F
    V -->|"Healthy hold and budget recorded"| H3{"08 Close · H3 · On-call SRE closes"}
    H3 -->|"Closed"| L["P3 · Investigator can draft lessons"]
```

The gates bind different facts. **H1** approves a particular finding and evidence snapshot for planning. **H2** approves a realized Git change for merge. **H3** closes a particular recovery cycle. A material change to the finding invalidates dependent plans and grants. An unrelated measurement may change urgency without invalidating the diagnosis. A changed PR head, base or diff requires fresh H2. A missing or unhealthy recovery interval restarts the hold.

### How task priority changes

Schedule **eligible work** across incidents. In the proposed demo policy, a new scoped anomaly starts at **P2**. A covered five-minute interval with at least 100 eligible payments and at least 10% failures promotes foreground work to **P1**. A recorded response deadline due within two operational minutes also qualifies. Two consecutive fully covered, adequate-volume, non-overlapping windows below threshold and clearance of any urgent deadline allow demotion. The versioned scheduling policy is independent of paging, incident severity, model choice and authority.

For example, 120 failed payments out of 1,000 promote an investigation from P2 to P1. Waiting for H1 releases the model slot. When H1 commits, the Planner inherits the **current** urgency from a fresh calculation. If impact has subsided it can start at P2. After closure a lessons draft joins **P3**. After 15 operational minutes a runnable P3 job may age into P2. Equal priority sorts by earliest deadline, oldest ready time and stable task ID. Persist each transition and its reason. Let an active provider call yield at a bounded step. Handle timed verification, stop, grant revocation and effect reconciliation independently of model capacity.

## Evidence and SLO policy

1. **Admit a run.** Record dataset ID, source commit and file hashes, seed, adapter/profile, SLO and agent policy versions, time mapping and whether external effects are allowed. Keep challenge reference labels outside the inputs sent to the model. Separate original, corrected, supplementary and execution-enabled runs. A historical replay reads retained decisions without invoking OpenAI or dispatching effects.
2. **Fence all reads at the decision time.** Store source time, arrival time and the run watermark. In the baseline, a query ending at 02:01 exposed a 02:05 metric, and a pre-sync revision query exposed the later 01:56 sync. Split commit, merge, sync attempt and applied facts. Withhold undated observations until their knowledge time is established; otherwise mark timing unknown. Replace the process-cached mutable fixture clock with an immutable per-run/per-query cutoff. Lease, HTTP and stop deadlines use the operational clock. [Fixture adapter](../../backend/adapters/fixtures/part1.py) · [Composition root](../../backend/config/container.py)
3. **Count outcomes reproducibly.** Separate raw attempts, logical payments, eligible failures, canary and limiter exclusions, and per-route or merchant scope. Deduplicate exclusions by request; show each rule's counterfactual. Burn is the measured eligible error fraction divided by the allowed error fraction. Keep undefined denominators and unavailable customer identities explicit. Monthly remaining budget requires measured history or a declared opening ledger.
4. **Version the covered-window profile.** Keep the shipped `observed` profile and its tests reproducible. For the proposed operational profile, require both covered windows and at least 20 eligible requests per window. Apply the configured comparator on 1h/5m at 14.4×, 6h/30m at 6×, 24h/2h at 3× and 72h/6h at 1×. Page tier 1 and ticket tiers 2–4 in this profile, as the shipped policy does. Corrected A measures 4,260/30,000 failures and 142× short burn; its five minutes provide only 1/12 of the hour. A P1 investigation can start while the long-window page decision remains unknown. [Shipped policy](../../backend/config/slo.yaml) · [Current policy tests](../../backend/tests/unit/test_slo_traps.py)
5. **Retain what the operator saw.** Qualify IDs by run, dataset, source and record. Save time bounds, query, typed values, coverage and digest. Join logs and spans on trace or request ID; preserve the looser confidence of time-and-label matches. Link Git, GitOps, Kubernetes audit and feature flags through actual target identity and effective time. In live mode, ingest scraped metrics and OTLP logs/traces through the Collector and retain the exact backend query. Source gaps and contradictory evidence travel with the finding.

## Operations and architecture decisions

| Decision | Consequence and proof |
|---|---|
| Extend the repository's modular backend | Keep framework imports in adapters/entry points. Run the existing boundary tests, then fail over between the existing replica names with a pending receipt. |
| One persistent incident stream and run-scoped evidence | Rebuild a projection from stored facts without a provider call. Concurrent replays with different cutoffs cannot reveal later facts to each other. |
| Two bounded model roles share a worker and a project-scoped OpenAI provider | Keep separate prompts, allowed tools and output schemas. A real model decision on corrected A, an abstention on withheld evidence, and one deduplicated reviewed handoff are required demonstrations. |
| Admit effects with an outbox and stable provider identity | Separate acceptance, dispatch and observed outcome. A worker crash after PR creation followed by a retry yields one PR. Missing external confirmation leaves the effect pending reconciliation. |
| Govern managed resources through Git and verify customer recovery | An authorized platform engineer reviews the exact diff. A merged PR and an observed applied revision are recorded separately. The on-call SRE can close only on a current verified hold and a budget entry. |

**Operations.** Export heartbeat and oldest runnable age per lane, model duration/usage/error class, time at H1/H2/H3, evidence coverage, verification lag and effect retries. Monitor API readiness and the worker from outside the worker. Keep the current database-readiness distinction: provider degradation stays visible while stored history remains readable. On provider outage, persist the attempt and show the labelled rules/manual path. On database loss, stop admitting writes. Reconcile previously issued effects on recovery. Exercise a real API failure, provider timeout and controller drift before claiming operational coverage.

**Release boundary.** The earliest demonstrable increment ends at a saved plan. A complete recovery additionally requires independent provider and symptom observations. Full challenge coverage includes the live signal stack, advanced scenarios, negative controls and restart evidence. [Delivery and acceptance](delivery.md)
