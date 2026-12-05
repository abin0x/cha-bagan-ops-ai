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

5. **Stage an agent-loop incident for the Agent segment.** A trajectory is stored only when the worker runs
   the agent loop, and `ports.yaml` is read once at start:
   1. Set `loop: agent` under `reasoning` in `backend/config/ports.yaml`, then
      `docker compose restart api1 api2 worker`. The Agent page then shows the loop as `agent`.
   2. No more than 10 minutes before the demo (a plan waiting for its release escalates after 10 minutes),
      as `sre1` start a second `corrected/scenario-A` incident and confirm its finding (H1). Wait until it
      reaches `PROPOSED` and open `http://localhost:8080/operator/<incident id>` in its own tab.

6. **Tabs, in this order:** Overview (`/overview?range=1h`), SLO and Diagnosis on `corrected/scenario-A`,
   the staged incident, the agent-loop incident on `localhost:8080/operator/<id>`, Diagnosis on
   `advanced/scenario-Q`, Agent, Platform health, and a terminal ready with
   `python tools/chaos/kill_instance.py` (needs `CHABAGAN_OPERATOR` and `CHABAGAN_OPERATOR_PASSWORD`).

7. Close other applications. The machine needs about 2 GB free for the stack and the console.

## The three minutes

| Time | Screen | Do | Say |
|---|---|---|---|
| 0:00–0:15 | Overview | Point at the success rate, open incidents and "Needs a decision" | Payment reliability at a glance. Each figure comes from stored incidents and measured requests; a bucket without data says so instead of showing zero. |
| 0:15–0:35 | SLO, corrected A | Exclusions, ladder, budget card, affected routes | Failures after three exclusion rules. Tier 1 pages at 14.4× over 1 h and 5 min; tier 2 opens a ticket. 98.356% of the 30-day budget is left and it runs out in about 4 h 59 m at this burn. Three payment routes are affected. |
| 0:35–0:55 | Diagnosis, corrected A | Severity reason, cause, evidence ids, ruled-out changes | SEV-1 because tier 1 (threshold 14.4×) fires. Cause: the DestinationRule for ledger-service, two pool fields changed in one change, each claim tied to evidence ids. |
| 0:55–1:35 | Staged incident | Show PR diff, CI, merge, applied revision, five healthy minutes; close as `sre1` with a rationale | The agent proposed; people decided. Release needed each hold named by an allowed role, the merge needed H2, and closure needs measured recovery. Every decision is in the audit trail. |
| 1:35–2:25 | Agent-loop incident, then Diagnosis on Q | Steps 1 to 3 of [the Agent segment](#the-agent-segment); then Diagnosis on `advanced/scenario-Q` | The AI is a bounded agent: one typed tool per step, budgets checked before each step, every call checked against the allowlist and the tool's schema. Autonomy is set per incident by a named SRE; no model output can raise it. Text in the telemetry that reads like an instruction is flagged and not obeyed. |
| 2:25–3:00 | Terminal, then Platform health | Run `kill_instance.py`; then show components and alerts | One API instance killed mid-incident: zero failed requests, the replayed command applied once. Platform health shows the worker, the queue and the three alerts. |

## The Agent segment

Steps 1 to 3 fit in the 50 seconds. Steps 4 to 6 are for a judge who asks. All of them are on
`http://localhost:8080/operator/<agent-loop incident id>` as `sre1` unless a step says otherwise.

1. **Trajectory.** The "Agent trajectory" table: each step's tool, its arguments, the outcome, the
   guardrail decisions and the tokens. The run ends with `propose_*` accepted. The same steps are served by
   `GET /incidents/<id>/trajectory` from the event stream `agent:<id>`.
2. **Held at L2.** "Autonomy level": choose `L2`, write a rationale, **Set level**. In "Circuit-break one
   route (simulated)", tick the three holds (`human_recency`, `emergency`, `self_heal`) under the first
   route and press **Request circuit-break (simulated)**. The action shows **held** by `autonomy`:
   "circuit_break_single_route needs L3".
3. **Run at L3.** Set the level to `L3` with a rationale. The held action is evaluated again at once and
   shows **executed** ("every guard passes"). The cluster is simulated and every record says so.
4. **Edited plan.** "Edit the plan before release": change a value, write a rationale, **Record the
   edit**. "Recorded plan edits" shows who, when, why, before and after. A value of `0` is refused with
   `invalid-rollback-target`. The release now uses the edited values and the old digest is refused.
5. **Kill switch.** `localhost:8080/operator` → "Platform kill switch" on, with a rationale. The incident's
   level in force drops to `L0` and the agent loop stops before its next step. Switch it off again.
6. **Case R.** `localhost:8080/operator` → start "Case R · Model output guardrails". Its page shows
   "Model fault trajectory": each recorded faulty output with its decision, guardrail layer and code, then
   the escalation to manual review with the reason, the outputs checked and `0` effects. The live worker
   still runs the older seven-output replay that stops at the repeat limit; the nine-output replay through
   the agent loop that ends on the step budget runs in the tests
   (`backend/tests/replay/test_agent_case_r.py`). Use the operator form, not the console's **Run fault
   replay** button: in Django mode that button sends the console's own CSRF header and is refused.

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
