# Phase 3 verification record

The native runs used Windows, Python 3.12, PostgreSQL 16.16, Git, and the pinned telemetry binaries in the repository's telemetry profile. The API used Django and actual local sockets. Fixture reads used the corrected A–H inputs, the shipped I–Q inputs and all ten shipped variants. Case R used the shipped model-failure input and the persisted worker path. Disposable loops used separate databases and ports.

## Requirements

| Requirement | Observed evidence and remaining check |
| --- | --- |
| R1 · Indicator and budget | A–H Django counts, exclusions and objective tests passed. Verified closure recorded the controlled Case A budget. An ongoing 30-day budget balance needs longer input history. |
| R2 · Attribution | Django loaded both A configuration fields with supporting metric, log and trace references. P abstained with a missing-evidence question. |
| R3 · Impact | Corrected cohort counts, retry amplification, service/pod severity and latency fixture coverage passed. Broader route impact needs N's second histogram. |
| R4 · Action safety | Exact role, revision, argument and stop checks passed on controlled A. F and G were evaluated as fixture diagnoses. The full ordered safety chain is still unverified on every execution path. |
| R5 · Durable command effects | Native PostgreSQL and two Django replicas preserved one original command receipt through concurrent delivery, a dropped client response and replica loss. Duplicate and conflicting submissions were audited. A separate process was terminated after the local Git PR and after merge. Both reconciled by the original effect key. |
| R6 · Closure and escalation | Controlled A reached named H3 after an independently measured hold. H showed the failed rollback and blocked a repeat in replay. The live monitored-outage and H escalation path remains unverified. |
| R7 · Collector | Native OTel, Prometheus, Loki and Tempo returned one matched probe through Django. A 90-second Collector stop marked metrics stale and resumed with one successful probe increment. Broken propagation, split sampling and exemplar-loss coverage still needs a full live fault run. |
| R8 · Paired SLO | Tier 2 fires at 6× when both windows qualify and records a ticket; only tier 1 pages. The covered profile tests reject missed samples and low traffic. The advanced replay checks exercised minute-series reset and gap arithmetic. Occurrences versus timeslices, rule export, and full-duration production monitoring evidence remain open. |
| R9 · Query and correlation | Django resolved a live metric, Loki LogQL and Tempo trace for the same probe. Scope, cutoff, caps, stable identifiers and partial unavailability are handled by the read adapters. Live exemplar correlation and persistent query replay across backend retention remain open. |
| R10 · Causal ranking | I–Q and all ten variants went through Django read routes and the ranked-evidence replay suite. Live change feeds accept four named JSONL inputs. A multi-source live diagnosis with real feeds still needs a run. |
| R11 · Git Saga | Controlled Case A used real local Git refs, exact H2, conditional merge and independent applied-revision observation. Conflict, denied sync and slow Flux variants were read in replay. Their live recovery and compensation paths remain open. |
| R12 · Separate verification outcomes | Native Case A blocked recovery when a hold sample was missing. M shows cause removed and symptom persists. The M supplement establishes a retry amplifier and an escalation, with the held load-shedding workflow still open. |
| R13 · Platform observability | Independent native Prometheus fired and cleared paired burn, worker stall and controller drift. Tempo returned a commander trace with linked observe, correlate and query spans. Production-duration paired burn, Alertmanager webhook delivery and a hosted model trace still need a runtime check. |
| R14 · Learning | A named Case I H1 correction changed a later variant's review recommendation on identical evidence. The seven-example development check recorded 4/4 attributed cases correct, 2/2 correct abstentions, 65/65 resolvable evidence paths, and 4/7 attribution coverage. Corrections are limited to compatible advanced replay evidence. |
| R15 · Human-controlled agent | Named stop and incident takeover hold new agent steps and Git effects. Resume invalidated a prior H2 review. Hosted requests used controlled responses in this run. The paid provider run and identical L2/L3 action demonstration remain open. |
| R16 · Guardrails | Q flagged both untrusted records. R persisted schema, evidence, tool and policy verdicts and stopped on the third repeated plan with no external effect. A full production resource-budget matrix for tools and rolling action rates remains open. |
| R17 · Failover | Two real Django processes sharing native PostgreSQL preserved the signed-in receipt when one process stopped. The Compose runner is included. Docker and HAProxy were unavailable on this host, so balancer routing/timing and the deployed browser run remain open. |

## Cases and coverage

- Corrected A–H and advanced I–Q passed the deployed Django read-path checks. The ten variants also passed. These checks inspect observable facts and include read-only outcomes for F, G, H and M.
- R ran from an authenticated incident start through the real Django worker and PostgreSQL. It checked seven responses, skipped two after the stop, escalated once and created zero recovery rows. The guard suite tested all nine vectors independently.
- J, M and P supplemental controls extend the demand, retry and aligned-gap evidence without modifying the organizer pack. The second latency histogram for N, full corroborating dependency topology for O and a held live load-shedding action for M remain open.

The advanced manifest SHA-256 was `db4b3353af291bdf02099a267a74df8f541bcd17f1f454b9a981b9d321718e28`. The Case R input SHA-256 was `09e8ff1c7edf50ee4318eae985279a4a502774eb1b8f6110cb7731bf7b2fbbcd`. The native Collector restart increased the probe counter from 1 to 2. The native commander instrumentation check resolved Tempo trace `c7d4f682d4b44cebde925e32910b071a` in its disposable volume.

## Reproduce

1. Run the two backend fixture checkers and `python -m pytest -q -m 'not live_openai'` from `backend/` against a disposable PostgreSQL database.
2. Run `python backend/tools/check_case_routes.py --origin http://127.0.0.1:8080` at the application entry point. Check R using the incident picker or `tests/integration/test_handoff_jobs.py`.
3. Use [the live probe and outage instructions](../README.md#verify-the-local-telemetry-pipeline), [the monitoring runbook](monitoring.md), [the failover runner](failover.md) and [the learning evaluation](learning.md). Record runtime, source version, timestamps and effect IDs separately for each native, Compose and supplemental run.
