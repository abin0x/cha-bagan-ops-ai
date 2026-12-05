# ADR 0005: Safety chain as ordered guards with configuration

Status: accepted for the rules; integration is partial. This record describes the code at commit `21e990d` (2026-12-05).

## Context

Before the platform changes anything in a service mesh, several independent conditions must hold. A human may have just changed the same object. The change may have been declared an emergency. Another controller may own the object and undo a direct change. The proposed rollback value may itself be broken. The challenge names eight such conditions and builds traps around them: in scenario H the previous value is `0` and passes every other check; in scenario G a self-healing controller is already fighting an earlier change; in scenario F the change is 22 minutes old and marked as an emergency.

Written as one function with nested conditions, these rules would be hard to test one at a time, and a reader could not see which rule decided or what else stood in the way.

## Decision

**Eight guards, each a small class.** A *guard* answers one question about a proposed action and returns `pass`, `hold` or `refuse` with a one-line reason and the ids of the records it used. The guards are in [`backend/core/safety/guards/`](../../backend/core/safety/guards/): `human_recency`, `emergency`, `self_heal`, `sync_window`, `idempotency`, `blast_radius`, `autonomy`, `approval`. Each has its own unit test file under [`backend/tests/unit/`](../../backend/tests/unit/) (`test_guard_*.py`).

**One order, kept in configuration.** [`backend/config/safety.yaml`](../../backend/config/safety.yaml) lists the order and every threshold. The parser in [`backend/core/safety/policy.py`](../../backend/core/safety/policy.py) requires the list to name each of the eight guards exactly once, so a guard cannot be dropped by leaving it out. The file is read on every request; a file that fails validation is rejected as a whole and the last valid version stays in force.

**All results recorded.** The chain in [`backend/core/safety/chain.py`](../../backend/core/safety/chain.py) asks every guard, also after one has held or refused. The first guard in the order that does not pass is the *deciding* guard. The record therefore shows everything that stands in the way of the action, with the deciding guard marked.

**Hold versus refuse.** A *hold* can end: an approval by a named human with a listed role ends the holds of `human_recency`, `emergency`, `approval` and the "not established" case of `self_heal`; the end of the window ends a `sync_window` hold; a change of level ends an `autonomy` hold. A *refusal* cannot be approved away: a controller conflict, a plan already applied, too large a blast radius. In the assessment a hold leads to the status `AWAITING_APPROVAL` and a refusal to `ESCALATED`. A guard that lacks a fact it needs holds with a reason that starts "not established"; it never assumes the fact.

**The 30-minute boundary.** `human_recency.window` is `30m`. The age of a human change runs from its sync time when one is recorded, otherwise from its commit time, to the dataset's decision time (see [ADR 0004](0004-decision-time-from-telemetry.md)). A change is recent when its age is less than the window. A change exactly 30 minutes old is not recent and the guard passes; `human_recency.at_exactly_window: hold` reverses that. An author who is not a known bot and not one of the platform's own identities counts as a human, and when automation wrote a commit that a person merged, the person who merged answers for it.

**Rollback-target validation before the chain.** [`backend/core/safety/target.py`](../../backend/core/safety/target.py) checks each value the action would put back. An unknown previous value, or one below the lowest legal value of its field (`min_valid` in [`backend/config/mechanisms.yaml`](../../backend/config/mechanisms.yaml)), is refused before any guard runs, and the action is reported with `offered: false`. This is how scenario H ends in `ESCALATED` with `invalid-rollback-target`.

**Where it runs.** The use case is [`backend/core/usecases/safety.py`](../../backend/core/usecases/safety.py). `GET /api/datasets/<set>/<name>/diagnosis` returns its answer as a `safety` block for the action the diagnosis leads to. The full description of each guard is in [`docs/safety-chain.md`](../safety-chain.md), and the decisions for the shipped datasets are a table-driven test in [`backend/tests/replay/test_safety_datasets.py`](../../backend/tests/replay/test_safety_datasets.py).

## Consequences

Each rule is tested alone, the order and thresholds can be changed without code, and a reader sees every objection at once. For `corrected/scenario-C`, for example, the block shows three holds (`human_recency` at 25 minutes, `self_heal` not established, `approval` missing) and names the first as deciding.

What is not wired yet, as of this commit:

- **The incident command routes do not run the chain.** Releasing a plan (`POST /incidents/{id}/actions`), approving a merge and closing are checked for role, revision, state and the kill switch in [`backend/adapters/persistence/recovery.py`](../../backend/adapters/persistence/recovery.py). They do not call the safety use case. For `corrected/scenario-A`, the one dataset the controlled recovery accepts, the diagnosis shows the action held by `human_recency`, and a platform engineer can still release the plan through those routes. The policy does allow that role to clear this hold, but the command neither evaluates the chain nor records which holds the release accepted.
- **The chain's error codes are not returned by any command route.** `recent-human-change`, `approval-missing`, `emergency-change`, `controller-conflict`, `sync-window`, `already-applied`, `blast-radius`, `autonomy-level` and `invalid-rollback-target` appear only as `safety.error_code` in the diagnosis.
- **The assessment is not stored.** It is computed on each request and is not written to the incident's event stream.
- **Only the kill switch is live input.** On the diagnosis endpoint no approvals and no applied plans are passed in, so `approval` always holds there and `idempotency` sees only what the telemetry itself records.
- **Autonomy levels are evaluated, not exercised.** The shipped level is L1. No code path executes an action at L2 or L3.

Other costs: running all eight guards does work whose result cannot change the outcome once an earlier guard has refused, and the order in the file matters only for which guard is named as deciding, which a reader has to know.

## Alternatives considered

- **Stop at the first guard that does not pass.** This is the classic chain of responsibility and is cheaper. It was rejected because the operator would clear one hold only to meet the next.
- **One policy function.** Fewer files, but no rule can be tested or reordered alone.
- **A general policy engine with its own language.** It would make the rules data. It is another runtime and another language for eight rules that need time arithmetic, schedules and a lookup in the change history.
- **Treat an invalid rollback target as a ninth guard.** It was kept outside the chain because it is about the action itself and not about the moment: no approval and no later time makes the value `0` a valid connection limit, so the action is not offered at all.
