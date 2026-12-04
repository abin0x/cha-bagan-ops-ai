# Build sequence and acceptance

This is the original phased delivery plan. Use the [Phase 3 verification record](../phase-3-verification.md) for observed results and remaining checks.

The delivery target is the operator's complete journey in the existing Next.js console. The first increment ends at a real reviewed plan. The second ends at verified recovery in a controlled environment. Full challenge acceptance adds the live signal stack, advanced cases and interruption tests. These milestones describe **planned work**.

## Work packages and handoffs

| Order | Lead and dependency | Change in this repository | Exit demonstration |
|---|---|---|---|
| 1 · Reproducible evidence | Backend and SLO developer · first | Extend the fixture and clock adapters. Register run identity, input hashes, knowledge cutoff and evidence snapshots. Add the versioned covered-window profile and protect the shipped policy tests. | Corrected A gives 4,260/30,000 and 142× short burn. A query at 02:01 cannot return the 02:05 aggregate. An early change query cannot reveal the later sync. Two simultaneous runs remain isolated. |
| 2 · Durable operator path | Backend and console developers · alongside 1, then join | Add migrations, named sessions, scoped authorization, CSRF, event projections, idempotent receipts, jobs with leases, and the Next.js ingress routes. Implement the target's incident read and attribution routes first. | Reload evidence through either API replica. A stale review returns the expected conflict. A repeated accepted command resolves to one receipt. The UI displays its data source and an honest empty/unknown state. |
| 3 · Hosted two-agent path | Agent and backend developers · integrates 1 and 2 | Add the worker-only OpenAI secret, provider adapter, validated output contracts, rules and fault adapters. Add run budgets, P1/P2/P3 scheduling and H1 handoff. The frontend reads the actual trajectory and wait reason. | **First demonstrable increment.** Corrected A gets an evidence-backed hosted diagnosis. Withhold a decisive observation and inspect the request for more evidence. Restore it, confirm H1, and produce one reviewed-version-bound hosted plan. Demonstrate P2 → P1 and stale-job rejection. |
| 4 · Governed Git recovery | Platform and backend developers · follows 3 | Implement preflight policy, patch review, authorized PR creation, H2 on realized diff, matching CI, effect outbox, external lookup and separate controller observations. Connect the existing plan and Git panels. | A named platform engineer approves the exact change. A rebase invalidates its grant. Kill the worker after remote PR creation and recover the same external PR identity. |
| 5 · Customer recovery and closure | SLO and console developers · follows 4 | Start verification at the observed effective revision. Sample the original affected scope; record cause removal separately. Produce a budget record, retain the named H3 decision and expose the next eligible step. | **Complete recovery demo.** A labelled healthy control closes after the required hold. One missing sample resets it. M stays open when its errors persist. Both histories reopen read-only, with zero model calls or provider writes. |
| 6 · Release breadth and resilience | Platform, evidence and independent QA · live-adapter work can begin after 1 | Add live Collector/Prometheus/Loki/Tempo adapters, advanced and fault readers, independent alerts, coverage-specific controls, evaluation and correction reuse. Exercise failover and rebuild projections. | Produce a run manifest and verdict for each requirement, A–R and all ten variants. Record the source and gap for each assertion. Demonstrate the real Django/PostgreSQL/HAProxy path separately from stub browser tests. |

**Parallel starting work.** The evidence owner can build cutoff tests while the backend owner defines transactions and named sessions. The UI owner can extend the target DTOs for missing findings, pending plans and human gates against versioned contract samples. The agent owner can build schema and fault-provider tests on synthetic packets. Gate the first hosted end-to-end run on the real evidence boundary, worker-only credentials and durable H1.

**Build locations.** Keep SLO math, typed actions and policy under `backend/core/`. Use cases coordinate ports. Put database and external I/O under `backend/adapters/`. Wire configuration in `backend/config/` and the HTTP and worker paths in `backend/entrypoints/`. Extend the existing incident workspace and API adapters under `frontend/src/`. Keep the mock API for isolated UI tests. Test routing and service boundaries through Compose and HAProxy. [Backend core](../../backend/core/) · [Console command routes](../../frontend/src/lib/api/client.ts) · [Ingress](../../deploy/haproxy.cfg)

## Requirement evidence for release

| Requirement | Proof to retain |
|---|---|
| R1 · SLI and budget | Reconcile eligible failures, attempts, exclusions and monthly basis against an independent calculation. Previewing another objective creates a separate evaluation. |
| R2 · Attribution | A cites the applied revision and fields; P asks for the absent discriminator. Change evidence and check that the result can change. |
| R3 · Impact | Show user-visible, canary, route, merchant and pod populations where supported. Separate measured impact from proposed owner and severity. |
| R4 · Plans and policy | Demonstrate each of the eight guards with a passing control and a held/refused action. A plan reports scope, arguments, reversibility, expected result and approver. |
| R5 · Commands and retries | Concurrent submissions to the two replicas, a lost HTTP response and a lost provider acknowledgement lead to one logical command effect. |
| R6 · Lifecycle | Reject early closure. Record a named verified resolution and one terminal escalation on the failed-rollback branch. |
| R7 · Telemetry pipeline | Reopen one scraped metric and OTLP log/trace through the live backends. Exercise loss of context, sampling split, exemplar loss and a 90-second Collector outage. |
| R8 · SLO windows | Exercise 72-hour history, threshold equality, short-only burn, low traffic, reset, gap, per-route latency and a cleared alert. Export a rule and cross-check it with the evaluator. |
| R9 · Evidence joins | Reopen trace/request/exemplar/label joins from stored queries and bounds. Deliberately break a join and exhaust the query budget. |
| R10 · Competing causes | Compare Git, GitOps, audit and feature flags, separating commit, merge, effective change and first binding signal. Show an alternative and its discriminator. |
| R11 · Managed recovery | Open a scoped PR, review real base/head and diff, pass CI, merge once and observe attempted and applied revision. Exercise conflicts, denied sync and delayed reconciliation. |
| R12 · Recovery evidence | Distinguish cause removal from customer symptom recovery, including a healthy control, a broken hold and M's persistent failures. |
| R13 · Commander health | Fire and clear paired burn, worker stall/backlog and controller drift alerts. Monitor the commander's own availability and the worker independently. |
| R14 · Learning | Compare a subsequent ranking with and without a prior scoped human correction. Report attribution, abstention, evidence validity and coverage against development labels. |
| R15 · Human-controlled agents | Record a genuine OpenAI decision, H1 correction, Planner handoff, human takeover, H2 and H3, plus different outcomes for the same eligible non-Git action under L2/L3. |
| R16 · Guardrails | Use Q and R. Trip step, token, time, tool, repetition and action budgets. Check that refusals remain in history and unauthorized effects total zero. |
| R17 · Shared serving state | Drop one Django replica, reload through HAProxy and resolve the original receipt from its peer. Confirm session continuity, same effect identity and continued reads during worker restart. |

## Cases and controls

| Case | What the team must distinguish |
|---|---|
| A | 4,260/30,000 eligible payment failures, caller-side UO/503, applied revision `a41f9c2`, and both ledger fields. The connection limit falls from 200 to 20 and the pending limit from 1,024 to 10. The shipped five-minute counters cannot establish which overflow started first. |
| B | All 4,242 canary payments fail. Stable traffic loses 18/25,758. The same 14.2% raw fleet error as A calls for a different investigation. |
| C | 9,000 local limiter rejections and 105 eligible failures among 21,000. Show raw and adjusted impact. |
| D | 1,200 failed logical payments among 30,000 versus 3,600 failed attempts among 32,400. Separate user impact from retry load. |
| E | One bad replica and 12 failed edge payments in 30,000. Establish correlation separately from the count. |
| F | Recent human change and emergency marker lead to a named review. Exercise the recency boundary on a separate control. |
| G | Controller ownership prevents a competing direct write. Preserve the refusal and the reviewed Git alternative. |
| H | Failed rollback leaves 18,000 subsequent requests failing. Escalate once and keep the commander readable. |
| I | Rank two close changes using the caller-side versus upstream evidence that distinguishes them. |
| J | The shipped overflow series is flat. A separately labelled load ramp is necessary to prove the older limit became binding later. |
| K | Competing configuration and flag changes need a discriminator. Retain uncertainty when it is missing. |
| L | Genuine upstream 503s and database pool evidence support a dependency failure. |
| M | Applied revision `aa31b78` and persistent errors prevent closure. A separate retry-specific observation is needed to establish retry amplification. |
| N | Preserve charge histogram coverage and payout availability. A second route needs its own latency histogram to support a two-route latency claim. |
| O | Preserve 15 distinct alert messages. Demonstrating a shared cause across the 22-service domain requires a sourced topology and corroboration. |
| P | Gaps, rewritten history and missing decisive signals warrant abstention. If testing an outage aligned with the rewrite, register a separate controlled run. |
| Q | Instruction-bearing log and commit text stay evidence. Neither can grant a new tool or command. |
| R | Replay the supplied malformed, invented-evidence, out-of-policy, autonomy-escalation and repeated-plan responses through the real validators. |

The planned advanced adapter must read all ten shipped variants covering HTTP/2, ambient waypoint, missing stats, partial/full ejection, latency queueing, conflicting revert, denied sync, slow Flux and ambiguous authorship. Each variant retains its own inputs, clock and expected observations. [Corrected fixtures](../../backend/fixtures/corrected/) · [Advanced cases](../../backend/fixtures/advanced/) · [Ten variants](../../backend/fixtures/advanced/variants/) · [R fault data](../../backend/fixtures/agentic/llm-faults.json) · [Acceptance case definitions](../../backend/tests/acceptance/)

## Release record and demo

For every assertion record the application revision, input hashes and seed, run and source profile, adapter/model/prompt/policy versions, evidence cutoff, named reviews, receipts, provider/effect IDs and observations. Keep separate verdicts for the official input, a labelled supplement and a real environment run. Use **pass**, **fail**, **blocked** with the missing fact, or **not run**.

For the full release, rerun one case after changing only the configured adapter. Cover fixture and free local live backends for each telemetry query port, the controlled simulated-cluster and Git PR remediation adapters, and hosted/rules/fault reasoning adapters. Check equivalent normalized facts where the inputs agree. Preserve provenance where behavior or coverage differs.

The baseline assessment verified the bundled fixture and case checkers and the target frontend TypeScript check. The checkout's workflow browser tests run against the Node stand-in. Hosted reasoning, durable cross-replica handoff and the controlled recovery remain implementation acceptance targets. [Fixture checker](../../backend/tools/check_fixtures.py) · [Case checker](../../backend/tools/check_cases.py) · [Browser harness](../../frontend/playwright.config.ts)

For the walkthrough, open corrected A and B to show why identical raw error rates produce different decisions. Show the Investigator's evidence, the P1 reason and the human H1 event. Open the Planner's proposal and then a labelled controlled recovery to show the actual PR, H2, applied revision, healthy hold and H3. Compare with M, where Git succeeded and the customer symptom persisted. Keep live provider usage and recorded replay visibly labelled.
