# ADR 0001: Hexagonal core with ports and adapters

Status: accepted. This record describes the code at commit `62c79bd` (2026-12-05).

## Context

The challenge requires a hexagonal architecture. In that style the decision logic sits in a domain core that knows nothing about frameworks or outside systems. The core reaches each outside system through a *port*, which is an interface the core owns, and an *adapter*, which is an implementation of that interface kept outside the core.

Two things in the judging make this more than a formality. Judges swap an adapter by configuration, and they regenerate the fixture data with another seed and other identifiers. Decision logic that depends on where telemetry comes from, or on a particular file, fails both.

The backend is a Django project, and Django makes it easy to put rules in views and models. A written rule was needed to stop that.

## Decision

**Boundary rule.** Code under [`backend/core/`](../../backend/core/) may import the Python standard library and `core` itself. Every other import is a violation: a web framework, a database driver, an HTTP client, a model SDK, or one of our own adapters. A dynamic import (`importlib.import_module`, `__import__`) is also a violation, because its target is known only at run time and would be a way around the check.

**Architecture test.** The rule is a function, `find_violations`, in [`backend/core/boundary.py`](../../backend/core/boundary.py). It parses every file under the core and lists each import that breaks the rule. [`backend/tests/architecture/test_core_boundary.py`](../../backend/tests/architecture/test_core_boundary.py) runs it over the core, and also proves that the checker catches a framework import, a driver, an adapter, an import inside a function and a dynamic import.

**Ports.** [`backend/core/ports/`](../../backend/core/ports/) declares ten interfaces as `typing.Protocol` classes. Nine are driven ports (the core calls out): `MetricsQuery`, `LogQuery`, `TraceQuery`, `ChangeEventSource`, `Remediation`, `Reasoning`, `Notification`, `AuditStore` and `Clock`. One is a driving port (the outside calls in): `IncidentCommand`.

**Composition root.** [`backend/config/container.py`](../../backend/config/container.py) is the one module that builds adapters and hands them to the use cases in [`backend/core/usecases/`](../../backend/core/usecases/) (`slo.py`, `diagnose.py`, `safety.py`).

**Adapters chosen in configuration.** [`backend/config/ports.yaml`](../../backend/config/ports.yaml) names the adapter for four ports. The parser, [`backend/adapters/config/ports_file.py`](../../backend/adapters/config/ports_file.py), rejects an unknown port or adapter name.

| Key in `ports.yaml` | Choices | What it selects |
|---|---|---|
| `clock.adapter` | `fixture`, `system` | The `Clock` port |
| `metrics_query.adapter` | `fixture`, `live` | One object that serves `MetricsQuery`, `LogQuery`, `TraceQuery` and `ChangeEventSource` |
| `reasoning.adapter` | `rules`, `fault` | The `Reasoning` adapter used by the diagnosis endpoint |
| `audit_store.adapter` | `postgres`, `memory` | The `AuditStore` held by the container |

The file is applied when a process starts. An edit takes effect after the API instances and the worker are restarted, and `GET /status` says so for this file.

## Consequences

The SLO engine, the attribution engine, the severity rules, the safety chain and the lifecycle table are plain Python. The unit and replay tests build them directly, with no database and no web server. The fixture adapter and the live adapter (Prometheus, Loki, Tempo) answer the same four ports, so a diagnosis does not know which one it read from.

The costs and limits, as the code stands at this commit:

- **Incident orchestration lives in an adapter package, not in the core.** The functions that start an investigation, record a review, claim worker jobs and drive the controlled recovery are in [`backend/adapters/persistence/handoff.py`](../../backend/adapters/persistence/handoff.py) and [`backend/adapters/persistence/recovery.py`](../../backend/adapters/persistence/recovery.py). They hold workflow rules (state names such as `AWAITING_REVIEW` and `PROPOSED`, role checks, the reasoning budgets, the priority rule) next to Django ORM calls, and they import the composition root. The core's lifecycle table in [`backend/core/lifecycle/table.py`](../../backend/core/lifecycle/table.py) defines the ten statuses of the challenge. Unit tests, replay tests and the safety use case use it. The running incident flow does not consult it.
- **Not every port has an adapter.** `Notification` has none. `IncidentCommand` has no implementation: the API views in [`backend/entrypoints/api/handoff.py`](../../backend/entrypoints/api/handoff.py) call the functions in `adapters/persistence` directly. For remediation, the `RecoveryTarget` protocol is implemented by [`backend/adapters/remediation/local_git.py`](../../backend/adapters/remediation/local_git.py); the general `Remediation` protocol (`execute`, `undo`) has no adapter, and there is no simulated-cluster adapter.
- **Two selections bypass `ports.yaml`.** The worker builds the OpenAI adapter itself in [`run_worker.py`](../../backend/entrypoints/worker/management/commands/run_worker.py), so `reasoning.adapter` does not choose the model used for incident jobs. `handoff.py` builds `PostgresAuditStore` directly, so `audit_store: memory` does not move incident events out of PostgreSQL.
- **Indirection.** A new telemetry field has to be added in three places: the core record, each adapter, and the presenter in [`backend/adapters/presenters.py`](../../backend/adapters/presenters.py).

**What the lifecycle wiring changes.** Work on the `lifecycle-wiring` branch is in progress and is not merged at this commit. It adds `core/lifecycle/phases.py`, which maps each of the sixteen running states onto one of the ten statuses and declares, for every move between states, the table triggers it stands for. `handoff.py` and `recovery.py` then ask the table before they change a state, so a move the table has no row for is refused. It also adds an `IncidentCommand` implementation that the API views call. That implementation delegates to the same functions, so the transactions, role checks and budgets stay in `adapters/persistence` after that work as well.

## Alternatives considered

- **Rules in Django models and views.** This is the quickest route in Django. It was rejected because every decision rule would then need a database to test, and the boundary the challenge asks for could not be checked by a test.
- **A third-party import linter for the boundary.** It would add a dependency and a configuration file. The check in `boundary.py` is about sixty lines of standard library code and also refuses dynamic imports.
- **A dependency-injection framework.** One composition root of about 150 lines does the job and can be read from top to bottom.
- **Moving the orchestration into core use cases behind repository ports now.** This is the direction the design points in. It was not done in the time available; the lifecycle wiring is the first step.
