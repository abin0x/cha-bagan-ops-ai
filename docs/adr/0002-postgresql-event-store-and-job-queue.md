# ADR 0002: PostgreSQL as event store and job queue, no Celery or Redis

Status: accepted. This record describes the code at commit `21e990d` (2026-12-05).

## Context

Two API instances and one worker run at the same time and must agree on the state of every incident. An operator's command must be applied exactly once, even when the reply is lost and the browser sends it again, or when the instance that took it stops. Work that follows a command (a model call, opening a pull request) is slow and can fail, so it cannot run inside the web request.

The usual Django answer is Celery with a Redis or RabbitMQ broker. That adds a second stateful system, and a message can then be published without its database change, or the change committed without its message. The build machine also had about 2 GB of free memory.

## Decision

PostgreSQL is the only stateful component. It holds the event history, the job queue, the command receipts and the operator sessions. The tables are in [`backend/adapters/persistence/models.py`](../../backend/adapters/persistence/models.py).

**Append-only events with a stream version.** `EventRecord` is one row per event, with a `stream_id` (for an incident, its id) and a `version` that counts from 1. A unique constraint on (`stream_id`, `version`) lets the database decide between two writers. The `AuditStore` port in [`backend/core/ports/audit_store.py`](../../backend/core/ports/audit_store.py) appends after an expected version and raises `ConcurrencyError` when the stream has moved on; the adapter is [`backend/adapters/persistence/event_store.py`](../../backend/adapters/persistence/event_store.py). The model refuses to save an existing row or to delete one. The contract tests are in [`backend/tests/integration/test_audit_store_contract.py`](../../backend/tests/integration/test_audit_store_contract.py).

**Jobs claimed with a lease and `SKIP LOCKED`.** `ReasoningJob` is the queue. A worker thread selects the next due job with `SELECT ... FOR UPDATE SKIP LOCKED`, marks it running, and gives it a random lease token that expires after 120 seconds (`_claim` in [`backend/adapters/persistence/handoff.py`](../../backend/adapters/persistence/handoff.py)). A job whose lease has expired can be claimed again. A unique constraint on (incident, task, input revision) means one reviewed finding produces one planner job, however many times the review is submitted. The controlled recovery uses the same pattern on `ControlledRecovery` rows ([`recovery.py`](../../backend/adapters/persistence/recovery.py)).

**Events and jobs written in one transaction.** A command runs inside one `transaction.atomic()` block. That block stores the command receipt, updates the incident row, inserts the follow-up job and appends the event. Either all of it is committed or none is. This is the transactional outbox pattern with the job row in the role of the outbox message. A command that is refused raises inside the block, so its receipt is rolled back and the same idempotency key can be used again once the refusal is cleared. The same holds for a state change the lifecycle table does not allow ([ADR 0001](0001-hexagonal-core.md)): it raises before anything is stored.

**Model calls made outside the transaction.** `process_one` in `handoff.py` works in three steps. It claims the job and commits. It reserves the budget, records `reasoning_started`, and commits. It then calls the model with no transaction and no row lock held. A final transaction publishes the result only if the lease token still matches and has not expired; otherwise it records `reasoning_result_discarded`.

**Receipts.** `HandoffReceipt` is unique on (actor, route, idempotency key) and stores a digest of the arguments. The same key with the same arguments returns the first result. The same key with different arguments is answered with `409 idempotency-conflict`.

The worker loop is [`backend/entrypoints/worker/management/commands/run_worker.py`](../../backend/entrypoints/worker/management/commands/run_worker.py).

## Consequences

Both API instances read and write the same rows, so either can answer for an incident the other one started. [`backend/tests/integration/test_command_receipts.py`](../../backend/tests/integration/test_command_receipts.py) and [`backend/tests/integration/test_recovery_worker_crash.py`](../../backend/tests/integration/test_recovery_worker_crash.py) cover a lost reply, concurrent duplicates and a worker stopped in the middle of an effect.

The costs:

- **Polling latency.** An idle worker thread looks for work every 2 seconds (`WORKER_HEARTBEAT_SECONDS` in [`backend/config/settings.py`](../../backend/config/settings.py)), and the recovery steps are polled every 5 seconds. A job can therefore wait up to 2 seconds before it starts. There is no `LISTEN/NOTIFY`.
- **One database to operate, and one point of failure.** When PostgreSQL is unreachable, `/readyz` fails on both API instances, HAProxy takes both out of rotation and no command is accepted. There is one PostgreSQL instance and no replica.
- **Slow recovery from a dead worker.** A job held by a worker that died is picked up only when its lease expires, up to 120 seconds later. A model answer that arrives after the lease expired is discarded, so that call is paid for and then repeated.
- **Append-only is enforced in the model class.** `EventRecord.save` and `delete` refuse changes. There is no database trigger or permission that would stop an update made in bulk or from outside the application.
- **The incident row is a projection that is updated in place.** `HandoffIncident` is written in the same transaction as each event, and every read is answered from that row. Each event also records the lifecycle moves it made, and `replay` in [`backend/core/lifecycle/phases.py`](../../backend/core/lifecycle/phases.py) can rebuild an incident's lifecycle status from its stored events. Only tests call it ([`backend/tests/integration/test_lifecycle_wiring.py`](../../backend/tests/integration/test_lifecycle_wiring.py) checks that the rebuilt status equals the row's status after every event). The running platform never rebuilds a row from its stream, the findings, plans and recovery details in the row cannot be rebuilt that way, and incidents stored before commit `9247e65` carry no lifecycle records.
- **No general outbox.** Only the two job tables are drained. No event is published to another system, and there is no notification adapter.
- **Reads take a row lock.** The incident detail read locks the incident row so that the projection, jobs and history come from one version. Reads of one incident therefore queue behind a command on the same incident.

## Alternatives considered

- **Celery with Redis.** It is the standard choice and gives push delivery and scheduling. It was rejected because a job and its event could no longer be committed together, and because it adds two more processes to run on a small machine.
- **PostgreSQL `LISTEN/NOTIFY` to wake the worker.** It would remove the polling delay. It needs a dedicated connection per worker and still needs the polling path for a missed notification, so it was left out.
- **A separate event store product.** It would bring projections and subscriptions. It is a third system to operate for a volume of a few events per incident.
- **Current-state tables only, with an audit log added on the side.** This is simpler, but the history then is a copy that can drift from the state. Here the event is written in the same transaction as the state it explains.
