# Lifecycle statuses and running phases

The statement names ten incident statuses. They and the allowed transitions between them are data in [`core/lifecycle/table.py`](../../backend/core/lifecycle/table.py). The flow that the API and the worker run keeps finer states (a pull request being prepared, a merge waiting for its checks). Each of those is a **phase** of one status. The mapping and the list of moves the flow makes are in [`core/lifecycle/phases.py`](../../backend/core/lifecycle/phases.py).

## Mapping

| Running state (`phase`, also the old `state` field) | Lifecycle `status` | Meaning of the phase |
|---|---|---|
| `INVESTIGATING` | `ATTRIBUTING` | The investigator (hosted model, rules or fault replay) is reading the evidence. |
| `AWAITING_REVIEW` | `ATTRIBUTED` | A cause is named with evidence. A reviewer has not confirmed it yet. |
| `REVIEWED` | `ATTRIBUTED` | A reviewer replaced the finding of a manual run. A manual run has no planner, so the flow stops here. |
| `NEEDS_REVIEW` | `NEEDS_REVIEW` | The evidence is thin, the reviewer declined, the planner withheld a plan, or the fault replay stopped. |
| `DEGRADED` | `NEEDS_REVIEW` | Reasoning failed after its retries. The saved evidence waits for a person. |
| `PLANNING` | `PLANNING` | The planner (hosted model, or the rules adapter in a rules run) is working on the reviewed finding. |
| `PROPOSED` | `AWAITING_APPROVAL` | A plan waits for the platform engineer to release it. |
| `PREPARING_PR` | `EXECUTING` | The released plan is being opened as a pull request. |
| `AWAITING_H2` | `AWAITING_APPROVAL` | The open pull request waits for approval to merge. |
| `AWAITING_CI` | `EXECUTING` | The merge is approved and waits for matching checks. |
| `AWAITING_APPLY` | `EXECUTING` | Merged. Waiting for the controller to apply the merged revision. |
| `VERIFYING` | `VERIFYING` | The applied revision is being measured. No verified recovery is on record. |
| `AWAITING_H3` | `VERIFYING` | A verified recovery is on record and waits for a named acknowledgment and closure. |
| `CLOSED` | `RESOLVED` | Closed by the on-call SRE after the verified hold. |
| `RECOVERY_HELD` | `ESCALATED` | The recovery stopped on an error that only a person can clear. |
| `NO_INCIDENT` | none | See below. |

### States without an honest counterpart

- **`NO_INCIDENT` has no status.** The investigation found nothing to attribute, so the record is not an incident. None of the ten statuses says that: `RESOLVED` requires a verified recovery and a closure, and `ESCALATED` means a person was called. The API reports `"status": null` with `"phase": "NO_INCIDENT"`. The lifecycle events of such a record stop at `ATTRIBUTING`, where the investigation left them.
- **`DETECTED` is never a resting state.** Starting an investigation opens the incident as `DETECTED` and begins attribution in the same event, so no running state maps to it.
- **`REVIEWED` is a dead end of the running flow, not of the table.** It is `ATTRIBUTED` because planning never starts in a manual run. A rules run plans after its review; a rules finding that was left in `REVIEWED` earlier moves to `PLANNING` on its next correction.
- **`DEGRADED` in a rules run has no finding to review.** It is still `NEEDS_REVIEW`: a person has to look, but the review route cannot be used for it.
- **`RECOVERY_HELD` is `ESCALATED` with nothing that resumes it.** The table has `ESCALATED → PLANNING` (resume). The running flow does not use it yet.
- **The fault replay ends in `NEEDS_REVIEW`**, although its event is called `fault_replay_escalated`. The state was kept as it is.

## Moves

Every move the flow makes is declared with the triggers it stands for. A move with no trigger changes the phase inside one status. A move with several triggers passes through the statuses in between inside one event.

| From | To | Triggers |
|---|---|---|
| (start) | `INVESTIGATING` | opened as `DETECTED`, `start_attribution` |
| `INVESTIGATING` | `AWAITING_REVIEW` | `attribute_cause` |
| `INVESTIGATING` | `NEEDS_REVIEW`, `DEGRADED` | `request_review` |
| `INVESTIGATING` | `NO_INCIDENT` | none (leaves the lifecycle) |
| `AWAITING_REVIEW` | `PLANNING` | `start_planning` |
| `AWAITING_REVIEW` | `REVIEWED` | none |
| `REVIEWED` | `PLANNING` | `start_planning` |
| `AWAITING_REVIEW`, `REVIEWED` | `NEEDS_REVIEW` | `request_review` |
| `NEEDS_REVIEW`, `DEGRADED` | `REVIEWED` | `supply_review`, `attribute_cause` |
| `NEEDS_REVIEW` | `PLANNING` | `supply_review`, `attribute_cause`, `start_planning` |
| `DEGRADED` | `NEEDS_REVIEW` | none |
| `PLANNING` | `PROPOSED` | `request_approval` |
| `PLANNING` | `NEEDS_REVIEW`, `DEGRADED` | `request_review` |
| `PROPOSED` | `NEEDS_REVIEW` | `reject` |
| `PROPOSED` | `PLANNING` | `reject`, `supply_review`, `attribute_cause`, `start_planning` |
| `PROPOSED` | `PREPARING_PR` | `approve` |
| `PREPARING_PR`, `AWAITING_CI` | `AWAITING_H2` | `request_approval` |
| `AWAITING_H2` | `AWAITING_CI` | `approve` |
| `AWAITING_CI` | `AWAITING_APPLY` | none |
| `AWAITING_APPLY` | `VERIFYING` | `complete_execution` |
| `AWAITING_APPLY` | `AWAITING_H3` | `complete_execution`, `record_recovery` |
| `VERIFYING` | `AWAITING_H3` | `record_recovery` |
| `AWAITING_H3` | `VERIFYING` | `withdraw_recovery` |
| `AWAITING_H3` | `CLOSED` | `close` |
| `AWAITING_APPLY` | `INVESTIGATING` | `complete_execution`, `reinvestigate` |
| `VERIFYING`, `AWAITING_H3` | `INVESTIGATING` | `reinvestigate` |
| any recovery phase before `CLOSED` | `RECOVERY_HELD` | `escalate`, with the hold reason |

The table covers these moves:

- `PLANNING --request_review--> NEEDS_REVIEW`: planning can end without a plan (the planner failed or withheld one, or the reviewer withdrew the finding).
- `EXECUTING --request_approval--> AWAITING_APPROVAL`: a step of an execution can need its own approval. Opening the pull request and merging it are two decisions.
- `VERIFYING --withdraw_recovery--> VERIFYING`: a recorded recovery can stop holding under re-measurement. The row clears the record, so closure is refused again until a new recovery is recorded.
- `VERIFYING --reinvestigate--> ATTRIBUTING`: an unhealthy measurement starts one new investigation using fresh post-apply evidence. A later unhealthy result holds recovery. The follow-up plan needs its own approval.

Triggers the flow does not use yet: `start_execution`, `plan_no_action`, `approval_timed_out`, `verification_failed`, `resume`, `reopen`.

## One function, one answer

`change_phase(incident, target, reason="")` in [`adapters/persistence/handoff.py`](../../backend/adapters/persistence/handoff.py) is the only place a running state is assigned. It asks `phases.decide(source, target)`, which walks the declared triggers through the table. A move that is not declared, or whose row is missing from the table, raises. Through the API that is `409 invalid-transition`, the wrong-status conflict, and the transaction rolls back: no event, no receipt, no changed row. In the worker the error is logged and the step is tried again after its lease.

One move the worker used to make is no longer made. If the applied revision stops matching the merged one during verification, the earlier code returned the incident to `AWAITING_APPLY`. That would re-enter `EXECUTING` from `VERIFYING`, and the table allows execution only from planning or a granted approval. The worker now holds the recovery instead: `RECOVERY_HELD` (`ESCALATED`) with the reason `applied-revision-changed`, recorded as a `controlled_recovery_held` event. A person decides what happens next.

## What responses and events carry

- `GET /incidents` items and every incident projection carry `status` (the lifecycle status, or `null`), `phase` (the running state) and `state` (the same value as `phase`, kept for existing clients).
- Every event of an incident stream carries `payload.lifecycle` with `status` and `phase` as they stood after the event. An event that changed the phase also carries `moves`: for each move its `from_phase`, `to_phase`, `reason` and one step per table row (`trigger`, `from_status`, `to_status`).
- `phases.replay(incident_id, events)` turns those steps into `IncidentOpened` and `IncidentTransitioned` events and folds them with the lifecycle reducer (`core.lifecycle.rebuild`). The replay tests run a full Case A recovery and a held recovery and check that the rebuilt status equals the row's status after every event.
- Incidents stored before this change have no `lifecycle` records. They keep working, and their status is read from the mapping, but their streams cannot be rebuilt.

## The command port

[`IncidentCommand`](../../backend/core/ports/incident_command.py) is implemented by `DjangoIncidentCommand` in [`adapters/persistence/commands.py`](../../backend/adapters/persistence/commands.py). The API and operator routes call the port.

| Port method | Route | Use case |
|---|---|---|
| `start_investigation` | `POST /incidents`, `POST /agent/fault-replay` | `handoff.start` |
| `confirm_attribution` | `POST /incidents/{id}/attribution` | `handoff.review` |
| `execute_action` | `POST /incidents/{id}/actions` | `recovery.release` |
| `decide_approval` | `POST /incidents/{id}/approvals` | `recovery.approve_merge` |
| `record_verification` | `POST /incidents/{id}/verification` | `recovery.acknowledge` |
| `close_incident` | `POST /incidents/{id}/closure` | `recovery.close` |
| `history` | (no route yet) | the incident's event stream |

The port had a `propose_plan` method. The flow has no such command: confirming an attribution queues the planner and the worker runs it, so the method was removed rather than left without an implementation.

## What stays in the adapter

The orchestration stays in `adapters/persistence/handoff.py` and `recovery.py`: row locks, receipts, job leases, revision and digest checks, and the order of the Git steps. Each of those decisions is taken inside the database transaction that also writes the receipt and the event, and moving them would mean passing a unit of work through the core, which is a larger change than this step. The core owns the question the adapter must not answer on its own: whether a move is allowed.
