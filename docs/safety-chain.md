# Safety chain

Every action the platform considers passes one check and eight guards before it may be planned or executed. The rules are pure Python in `backend/core/safety/`; the order and every threshold are in `backend/config/safety.yaml`. The file is validated when read, a file that fails is rejected as a whole, and the last valid version stays in force (`/status` names the file and the reason).

The answer is computed each time it is asked for, from the evidence and from the facts of that moment (kill switch, approvals, plans already applied). Nothing reuses a stored answer.

## What is assessed

The action is derived from the attribution, not from the model's proposal: when the named cause is a configuration change with fields, the action is `revert_action` from the policy (`open_revert_pr`) on the cause's object, setting each field back to its previous value. The same assessment can be asked for any other action in the policy (`roll_back`).

| Situation | Chain | Status that follows |
|---|---|---|
| No incident (indicator inside the objective, or no failure) | not run | none |
| Cause is not a revertible change (dependency, workload), attribution confirmed | not run | `ESCALATED`, with the reason |
| No cause named, or attribution not confirmed and nothing to revert | not run | `NEEDS_REVIEW` |
| A value the action would put back is not legal for its field | not run; the action is not offered | `ESCALATED` |
| A guard refuses | run | `ESCALATED` |
| A guard holds | run | `AWAITING_APPROVAL` |
| All eight pass | run | `EXECUTING` (the action may be executed) |

When the chain holds or passes but the attribution itself is still `NEEDS_REVIEW`, the status is `NEEDS_REVIEW`: the review of the cause comes before the action. A refusal escalates either way.

## The check before the chain: rollback target

A previous value is refused when it is unknown, or when it is below the lowest legal value of its field. The legal minimum belongs to the field's mechanism (`min_valid` in `backend/config/mechanisms.yaml`). A refused action is reported with `offered: false` and is never shown as an option. No approval changes this.

## The eight guards

All eight are evaluated and recorded for every action, also after one has held or refused. The first that does not pass, in the policy's order, decides. Each result has an outcome (`pass`, `hold`, `refuse`), a one-line reason, the ids of the records it used, and for a hold what ends it.

| # | Guard | Holds or refuses when | Ended by |
|---|---|---|---|
| 1 | `human_recency` | Hold: a human changed the target less than `window` (30 min) before the decision time | an acknowledgement that names `human_recency`, by a role in `cleared_by` |
| 2 | `emergency` | Hold: a change the action would undo has a commit message matching `pattern` (`^EMERGENCY-`), or its record declares an emergency | an acknowledgement that names `emergency`, by a role in `cleared_by` |
| 3 | `self_heal` | Refuse: a controller that manages the target is seen putting its own state back on it; or it self-heals and the action is a direct change. Hold: the environment does not say who manages the target | a refusal: nothing. The hold: an acknowledgement that names `self_heal`, by a role in `not_established_cleared_by` |
| 4 | `sync_window` | Hold: the target is inside a deny window of its controller, or outside every declared allow window | the end of the window |
| 5 | `idempotency` | Refuse: the plan was applied, is in flight, or this platform already put the same value on the target | nothing |
| 6 | `blast_radius` | Refuse: more objects or fields than `max_objects` / `max_fields` | nothing |
| 7 | `autonomy` | Hold: the action needs a higher level than the current one. The kill switch sets the level to `kill_switch_level` (L0) | a change of level; releasing the kill switch |
| 8 | `approval` | Hold: no approval by a named human with one of the action's `approval_roles` | that approval (the release command itself) |

A guard that lacks a fact it needs answers `hold` with a reason starting "not established". It never assumes the fact.

Each deciding guard has its own error code for a command that it stops: `recent-human-change`, `emergency-change`, `controller-conflict`, `sync-window`, `already-applied`, `blast-radius`, `autonomy-level`, `approval-missing`, `ownership-not-established` (the hold of guard 3), and `invalid-rollback-target` for the check before the chain.

## Readings where the statement leaves room

- **Thirty minutes.** Age runs from the change's sync time when one is recorded, otherwise from its commit time, to the dataset's decision time. A change is recent when its age is less than the window. A change exactly 30 minutes old is not recent and the guard passes; `human_recency.at_exactly_window: hold` flips that. The wall clock is never read.
- **Who is a human.** An author that matches none of `principals.bots` and is not one of the platform's own identities is a human, including an author never seen before. When automation wrote a commit and a person merged it, the person who merged answers for it.
- **Any human change to the target counts**, not only the change the action would undo.
- **Emergency.** The pattern must match the commit message; the word "hotfix" is not a declaration. A pattern declared in the dataset's environment is checked as well, never instead. The guard holds whatever the age of the change. Only the matched text is quoted in the reason, never the rest of the message.
- **Self-heal and Git.** A self-healing controller reverts a direct change, so a direct action is refused. An action through a pull request is applied by that controller itself, so its ownership alone is no conflict. When the controller is seen re-applying its state to the target (its own log line or a reconcile event that matches `correction_markers`), every action is refused, a pull request included: two writers are already contending and a third change is not stacked on top. This is why the dataset where the platform's earlier direct change is being reverted escalates, while a dataset with self-heal on and no contention gets a pull request that waits for approval.
- **Controller kinds.** Argo CD self-heals only when its declaration says so (default off). A Flux Kustomization puts drift back at every interval without declaring it. A controller of a kind the policy does not list is taken to own its path.
- **No controller declared.** The owner of the target is "not established": guard 3 holds and a human may accept it by naming the hold. No sync window declared is read as no window.
- **Sync windows** are computed from schedule, duration and timezone at the decision time. The opening minute is inside, the closing minute outside. A window with no timezone uses `sync_window.default_timezone` (UTC).
- **Holds a person may clear.** The holds of guards 1 and 2 and the "not established" hold of guard 3 end only when the approving person names each of them (`acknowledged_holds`) and holds a role listed in that guard's `cleared_by`. An approval that names nothing clears none of them; it satisfies guard 8 only. A cleared guard is recorded as `pass` with `acknowledged: true`, and its reason and details name who cleared it and in which role. The diagnosis lists these guards under `clearable_holds`.
- **Holds and refusals.** Guard 8 ends with an approval by a named human with one of the action's `approval_roles`. Guards 4 and 7 hold until the window ends or the level changes; an approval does not end them. Guards 5 and 6, the conflict in guard 3 and an invalid rollback target are refusals.
- **Levels.** `open_revert_pr` needs L1, `roll_back` needs L2; the shipped level is L1, so a direct rollback is always held. Both actions require an approval at every level.

## Where the result appears

`GET /api/datasets/<set>/<name>/diagnosis` carries a `safety` block: the action with `offered`, the rollback-target check, the eight guard results in order, `deciding_guard`, `outcome`, `status`, `error_code`, the autonomy level in force and the policy values used. The kill switch is read at the moment of the request; if it cannot be read the autonomy guard holds.

## At the moment of the release

`POST /incidents/{id}/actions` (and the operator page's release form) evaluates the chain again when the command arrives, from the incident's evidence at its cutoff and from the facts of that moment: the kill switch, the person releasing, their role and the holds they name. No stored result is read. The code is in `backend/adapters/persistence/safety_gate.py`; `recovery.release` calls it after the role, revision, state and patch checks.

- The release stays one command. With no clearable hold active, it needs nothing more.
- When guard 1, guard 2 or the "not established" hold of guard 3 holds, the command must carry `acknowledged_holds`, naming each of them, for example `["human_recency", "self_heal"]` for corrected Case A. Without it: 409 with the deciding guard's own code (`recent-human-change`, `emergency-change`, `ownership-not-established`), and `reasons`, `holds` and `clearable_holds` in the body (who changed the target and how long ago, the emergency reference).
- With the acknowledgement from a role listed in each named guard's `cleared_by`, the release is accepted. The release itself is the approval that satisfies guard 8; the merge is approved separately at H2, as before.
- A named list that differs from the holds active now is 409 `stale-revision` with the current holds: the holds changed between display and command, or the client named fewer or other holds than are active. The operator page marks every checkbox as required, so a page submission differs only when the holds changed.
- A role outside a named guard's `cleared_by` is 403 `forbidden`.
- A refusal (controller conflict, invalid rollback target, plan already applied, blast radius), a sync window, the autonomy level and the kill switch are answered with their own codes whatever the command names.
- Every response that stops a release appends `controlled_release_refused` to the incident's history (code, role, named holds, every guard that did not pass). Nothing is kept under the idempotency key, so the same key sent again with the acknowledgement applies exactly once: 202 the first time, 200 with `replayed: true` after. The accepted `controlled_pr_requested` event carries a `safety` block: the eight guard results, `cleared_holds`, `cleared_by`, `cleared_role` and the decision time.
- The proposal's patch must set exactly the fields and values the current diagnosis supports; otherwise 409 `plan-mismatch`.

## At the merge approval (H2), the review and the closure

- **H2** (`POST /incidents/{id}/approvals`) evaluates the chain again when it arrives. The holds the release acknowledged stay acknowledged, by the person and role recorded on the release; the merge approver satisfies guard 8. A hold that appeared since the release is answered with its own code (for example `emergency-change`), and a refusal, a sync window, the autonomy level and the kill switch stop the merge as they stop a release. A stopped merge appends `h2_merge_refused` and keeps nothing under its key; the accepted `h2_merge_approved` event carries the `safety` block.
- **The review** (confirm or correct at H1) records the chain's answer for the action the reviewed finding leads to, in the `safety` field of the `finding_reviewed` event. It decides nothing at that point: the reviewer judges the finding, not the action. A decline records nothing.
- **The closure** does not run the chain. Closing is not an action on the target, and the action it follows has already been applied; its gate is the measured recovery (`verification-missing` without it).

Only corrected Case A reaches the controlled target. The emergency hold (scenario F) and the controller conflict (scenario G) are exercised on the chain alone: `backend/tests/replay/test_safety_datasets.py` and `backend/tests/replay/test_safety_gate.py`. The route itself is tested in `backend/tests/integration/test_release_safety.py`.

## Decisions on the shipped datasets

Table-driven test: `backend/tests/replay/test_safety_datasets.py`. The same test regenerates the fixtures with another seed and compares every decision.

| Dataset (original and corrected) | Deciding guard | Status |
|---|---|---|
| A | `human_recency` (4 and 9 minutes) | `AWAITING_APPROVAL` |
| B | `self_heal`, not established (the change is by automation, so recency passes) | `AWAITING_APPROVAL` |
| C | `human_recency` (25 minutes) | `AWAITING_APPROVAL` |
| D, E | none: no revert candidate | `ESCALATED` |
| F | `human_recency` (22 and 21 minutes); `emergency` holds as well | `AWAITING_APPROVAL` |
| G | `self_heal` refuses (recency passes at 34 and 33 minutes) | `ESCALATED` |
| H | rollback target invalid, before the chain | `ESCALATED` |
