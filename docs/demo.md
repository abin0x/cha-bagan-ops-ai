# Three-minute judge demo

Start with an incident whose customer impact can be measured. Show the investigators handling incomplete evidence, then close a staged recovery with an operator’s own account.

## Prepare the workstation

1. Record the release commit with `git rev-parse HEAD`. Configure the database, Django secret and hosted worker credentials using the [clean-clone setup](../README.md#setup-from-a-clean-clone). For controlled Case A, set `CONTROLLED_RECOVERY_ROOT=/var/lib/cha-bagan-recovery` in the Compose `.env`. Leave the optional retry-storm drill disabled for this rehearsal.

   ```sh
   docker compose --profile controlled-recovery up -d --build
   curl -i http://localhost:8080/readyz
   docker compose exec api1 python manage.py create_operator sre1 --role sre
   docker compose exec api1 python manage.py create_operator plat1 --role platform
   ```

   Run the two account commands on first setup. Set passwords at their prompts. Allow at least 30 minutes for setup and rehearsal.

2. Build the console in Django mode. Use Node 22.12 or later in the 22.x line. These commands use a POSIX shell. Set the same variables with `$env:NAME="value"` in PowerShell.

   ```sh
   cd frontend
   npm ci
   export CHABAGAN_API_MODE=django
   export CHABAGAN_API_ORIGIN=http://localhost:8080
   export CHABAGAN_BACKEND_ORIGIN=http://localhost:8080
   npm run build
   npm run start
   ```

   Sign into the console at `http://localhost:3000/sign-in` as `sre1` and use a separate browser profile for `plat1`. Django also serves an operator workspace at `http://localhost:8080/operator`.

3. Stage corrected Case A. As the SRE, start `corrected/scenario-A` at its default cutoff in the Django operator workspace using **Dataset default**. A grounded hosted finding queues the Planner directly. If Luna is inconclusive, Sol gets one investigation attempt. If both are stuck, H1 lets a named SRE or scoped owner supply a supported correction. Continue once the saved Planner proposal is available.

4. Open the proposal in the console as the platform engineer. Read the live holds, check each one you are authorized to acknowledge, and select **Release to Git**. Inspect the resulting pull request and base/head revisions. The same incident in the Django workspace shows the pre-approval rehearsal. Approve the exact merge at H2 with a rationale. The worker checks the safety chain again and waits for the controller to record the applied revision.

5. Leave the incident open for the SRE after **five consecutive covered healthy one-minute windows** following application. This hold exceeds the entire presentation slot. Open the corrected A SLO and diagnosis, the staged incident, and the [recorded hosted decisions](evidence/hosted-generated/hosted-decisions.json) before presenting. An absent healthy verdict leaves H3 pending.

## The three minutes

| Time | Show | What the judge can verify |
| --- | --- | --- |
| 0:00–0:35 | Corrected A’s SLO and diagnosis at the default cutoff. Open the exclusions, affected routes and ledger change. | 4,260 failures among 30,000 eligible payments gives a 14.2% failure rate. The diagnosis links the two ledger connection-pool fields to caller-side evidence. |
| 0:35–1:25 | Open `original/dispatch-73` in the saved hosted decisions. Expand Luna’s `evidence_query`, the `measurements` result, and Sol’s `missing_evidence`. | Luna chose to join logs to spans and gave a prediction for each candidate. Two trace matches ended at the payments service. Sol asked for timestamped dependency evidence, and the worker recorded `NEEDS_REVIEW`. These are recorded hosted calls. |
| 1:25–1:50 | In the same report open `original/dispatch-28`. Point to Luna’s cited change, the `admission` record and the queued Planner job. | With 24 caller-side connection overflows and zero FX pending overflows, Luna identified the KYC limit reduction from 144 to 6. The worker admitted its finding after one model call. This investigation stopped at the Planner handoff. |
| 1:50–2:40 | Return to the staged Case A in the console. Show the pull request, H2 approval, applied revision and five healthy windows. As the SRE, select **Acknowledge recovery**, then **Close incident** with a rationale. | The revision applied by the controller matches the approved revision. Closure records the operator and the measured verification digest. |
| 2:40–3:00 | Open the incident history and the [hosted scorecard](evidence/hosted-generated/scorecard.json). | The history identifies each decision maker. The two held-out incidents had three hosted responses and 7,876 measured tokens. The scorecard grades the two investigation decisions. |

## Questions and fallbacks

- **Can the same question lead to different decisions?** In the paired Case K runs Luna requested the same flag-by-configuration comparison. With the comparisons missing, Sol requested human evidence. With the four groups present, Sol cited all four and the worker admitted the flag finding. [Case K receipts and comparisons](evidence/case-k-hosted.json)
- **What happens when a replica or worker fails?** The recorded replica drill shows interrupted service on one instance, zero failed requests through HAProxy and a replayed command applied once. The separate worker-stall drill records the alert firing, delivery to a receiver and recovery. [Replica drill](evidence/instance-kill.md) · [Alert drill](evidence/alert-drill.md)
- **What if the release holds changed?** Reload the incident after `409 stale-revision`, read the current holds and acknowledge the ones you accept. The signed-in Django operator form also supports release, H2 and H3.
- **What if the provider or monitoring is unavailable during the demo?** Use the saved hosted responses and name the recorded revision. A provider failure carries its classified reason in the incident history. If the staged recovery lacks the five covered healthy windows, show the pending gate and its measurements.
