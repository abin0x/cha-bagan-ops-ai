# Demo script: three minutes, then two minutes of questions

The demo runs on the local Compose stack and the Next.js console in Django mode. Every number on
screen is computed from the fixtures and the stored incidents; nothing is typed in for the demo.

## Before the demo (start 30 minutes ahead)

1. **Stack.** From the repository root, on the latest `main`:

   ```sh
   docker compose up -d --build
   curl -s localhost:8080/readyz          # "ready" on api1 and api2
   ```

   For the alert screen add the monitoring overlay
   (`docker compose -f docker-compose.yml -f docker-compose.telemetry.yml -f docker-compose.monitoring.yml up -d --no-deps prometheus alertmanager alert-receiver`).

2. **Console, built in Django mode.** Rewrites are fixed at build time, so set the variables before `next build`:

   ```sh
   cd frontend
   export CHABAGAN_API_MODE=django CHABAGAN_API_ORIGIN=http://localhost:8080 CHABAGAN_BACKEND_ORIGIN=http://localhost:8080
   npm run build && npx next start -p 3000
   ```

   Without `CHABAGAN_API_MODE=django` the Incidents section answers "Sign in as a named operator (HTTP 401)".

3. **Accounts.** `sre1` (on-call SRE) in the main browser window and `plat1` (platform engineer) in a
   private window. Passwords come from the team's local accounts file and never appear on screen.

4. **Stage one recovery to the last human gate.** Verification needs five healthy minutes after the
   change is applied, which does not fit in three minutes, so prepare it:
   1. As `sre1`, Incidents → start `corrected/scenario-A` → confirm the finding (H1) with a rationale.
   2. As `plat1`, open the incident in the console. The release section lists the active holds
      (`human_recency`, `self_heal`) with the roles that may clear them. Tick each, then
      **Release to Git**. The button stays disabled until every hold is ticked.
   3. As `plat1`, approve the merge (H2) on the same page with a rationale.
   4. Wait until the verification shows five healthy minutes. Leave the incident at H3: do not close it.

5. **Tabs, in this order:** Overview (`/overview?range=1h`), SLO and Diagnosis on `corrected/scenario-A`,
   the staged incident, Diagnosis on `advanced/scenario-Q`, Agent, Platform health, and a terminal ready with
   `python tools/chaos/kill_instance.py` (needs `CHABAGAN_OPERATOR` and `CHABAGAN_OPERATOR_PASSWORD`).

6. Close other applications. The machine needs about 2 GB free for the stack and the console.

## The three minutes

| Time | Screen | Do | Say |
|---|---|---|---|
| 0:00–0:15 | Overview | Point at the success rate, open incidents and "Needs a decision" | Payment reliability at a glance. Each figure comes from stored incidents and measured requests; a bucket without data says so instead of showing zero. |
| 0:15–0:35 | SLO, corrected A | Exclusions, ladder, budget card, affected routes | Failures after three exclusion rules. Tier 1 pages at 14.4× over 1 h and 5 min; tier 2 opens a ticket. 98.356% of the 30-day budget is left and it runs out in about 4 h 59 m at this burn. Three payment routes are affected. |
| 0:35–0:55 | Diagnosis, corrected A | Severity reason, cause, evidence ids, ruled-out changes | SEV-1 because tier 1 (threshold 14.4×) fires. Cause: the DestinationRule for ledger-service, two pool fields changed in one change, each claim tied to evidence ids. |
| 0:55–1:35 | Staged incident | Show PR diff, CI, merge, applied revision, five healthy minutes; close as `sre1` with a rationale | The agent proposed; people decided. Release needed each hold named by an allowed role, the merge needed H2, and closure needs measured recovery. Every decision is in the audit trail. |
| 1:35–2:25 | Agent | Trajectory replay; the same action held at L2 and run at L3; an edited plan; the kill switch; Case R rejected and stopped by the step budget; Diagnosis on Q with its flagged instructions | The AI is a bounded agent with typed tools and five guardrail layers. (Fill in the exact clicks once Phase 8 is merged.) |
| 2:25–3:00 | Terminal, then Platform health | Run `kill_instance.py`; then show components and alerts | One API instance killed mid-incident: zero failed requests, the replayed command applied once. Platform health shows the worker, the queue and the three alerts. |

## If something goes wrong

| Symptom | Do |
|---|---|
| Incidents asks to sign in | Sign in at `/sign-in`. If it still says HTTP 401, the console was built without `CHABAGAN_API_MODE=django`. |
| Overview, Audit or Platform health says "Not available yet" | The stack runs an image older than `main`: rebuild with `docker compose up -d --build`. |
| Release answers `409 stale-revision` with the current holds | The holds changed after the page loaded. Reload, tick the holds now listed and release again. |
| The console misbehaves during release | The backend's own form at `http://localhost:8080/operator/<incident id>` lists the same holds. |
| The hosted model does not answer | The incident goes to `DEGRADED` with a manual-review outcome. Say so: it is the labelled degraded mode. |
| The live kill run fails | Show the recorded runs in [docs/evidence/](evidence/). |

## Questions to expect

- **Why does tier 2 open a ticket?** The statement lets a team choose its actions as long as the thresholds are shown; only tier 1 pages. The ladder is in `backend/config/slo.yaml` and on the SLO page.
- **How is the budget computed?** Burn rate times the share of the 30-day window the data covers. What was spent before the data starts cannot be measured, so it is declared (`opening_budget_spent`, 0) and labelled as declared.
- **What does the model do?** It proposes a finding or a plan from an evidence packet. Code checks the output, rules and people decide, and the key stays in `.env`, never in logs.
- **How do you avoid doing an action twice?** The receipt, the event and the follow-up job are written in one PostgreSQL transaction under the idempotency key; the kill run replays a command and shows one event.
- **What is not built?** Say it plainly, as the README lists it under "Partial" and "Not built".
