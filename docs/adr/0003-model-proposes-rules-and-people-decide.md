# ADR 0003: The model proposes; rules and people decide

Status: accepted. This record describes the code at commit `21e990d` (2026-12-05).

## Context

The platform uses a language model to explain an incident and to draft a recovery. A model can return malformed output, cite evidence that does not exist, propose an action outside policy, or follow text planted in a log line or a commit message. The challenge tests each of these (scenarios Q and R) and forbids invented confidence percentages. The platform also has to keep working when the model is unreachable or no key is configured.

## Decision

**One port, three adapters.** The `Reasoning` port in [`backend/core/ports/reasoning.py`](../../backend/core/ports/reasoning.py) has one method, `propose(request)`, which returns raw text and never raises. The caller treats the text as untrusted.

| Adapter | File | Where it is used |
|---|---|---|
| `openai` | [`adapters/reasoning/openai.py`](../../backend/adapters/reasoning/openai.py) | Worker jobs for the request-level datasets (`original/...`, `corrected/...`). Two roles: the Investigator names a cause, the Recovery Planner drafts a revert. One HTTPS request to the OpenAI Responses API per job, with a strict JSON schema |
| `rules` | [`adapters/reasoning/rules.py`](../../backend/adapters/reasoning/rules.py) | The `proposal` block of `GET /api/datasets/<set>/<name>/diagnosis`. Deterministic, no network |
| `fault` | [`adapters/reasoning/fault.py`](../../backend/adapters/reasoning/fault.py) | Replays the recorded bad outputs of scenario R to show that the checks stop them |

Incidents on every other dataset (`advanced/...`, `variants/...` and a live source) call no model. Their finding is the core's attribution, converted in [`adapters/fixtures/evidence.py`](../../backend/adapters/fixtures/evidence.py).

**Evidence projection before a hosted call.** [`adapters/reasoning/workflow.py`](../../backend/adapters/reasoning/workflow.py) builds what is sent. It keeps a fixed list of fields per record kind and of label names, replaces anything shaped like an API key, a bearer token or an e-mail address with `[redacted]`, cuts each string at 1,600 characters, and refuses a packet above 32,768 bytes. Raw log messages and commit messages are not on the list, so they are not sent.

**Output validation.** [`adapters/reasoning/contracts.py`](../../backend/adapters/reasoning/contracts.py) checks a hosted answer before it is stored: the exact set of fields, every cited id present in the packet, the impact record cited, the owner taken from the service directory, and each cited change being the latest synced revision of its field at the decision time. The plan's patch is rebuilt from the reviewed change records; text from the model cannot supply a field value. `check_output` in [`core/reasoning/contract.py`](../../backend/core/reasoning/contract.py) checks a proposal from the `rules` or `fault` adapter and collects every violation: malformed JSON, unknown fields, invented evidence ids, an action outside the allowed list, an `autonomy_level` key, and any percentage or numeric confidence.

**People decide.** A named SRE or the owner of the affected service confirms, corrects or declines the finding before a plan is drafted. A platform engineer releases the plan and approves the exact pull request. An SRE acknowledges the measured recovery and closes. The model cannot take any of these steps.

**Fallback to manual review.** A hosted call that fails for a transient reason is tried up to three times in total inside 120 seconds. Otherwise the job fails, the incident moves to `DEGRADED`, and the finding is replaced by a record that asks an operator to review the saved evidence. With no key configured the failure is `provider_not_configured`: no retry is made and no tokens are charged.

**Instruction-like text is data.** Log lines, change messages and span attributes are matched against `injection_patterns` in [`backend/config/mechanisms.yaml`](../../backend/config/mechanisms.yaml). A match is listed under `attribution.untrusted_instructions` with a short quotation and changes nothing in the diagnosis. On `advanced/scenario-Q` the commit message and one log line are flagged; the diagnosis still names the connection-pool change as the cause, and the proposal is a revert that waits for an approval.

## Consequences

A wrong or hostile model answer costs a retry or a manual review. It cannot change state, because every state change is a named human command or a rule.

What is not built, and what this costs:

- **No tool-calling loop.** Each job is one request and one structured answer. The model cannot ask for another query. It can only return `needs_evidence` with a question, which a person answers. A diagnosis that needs a second look at the telemetry therefore waits for a human.
- **Budgets.** The statement's agent budget lists 12 steps, 30 tool calls, 60,000 tokens, 300 seconds, 2 identical plans, 3 actions per hour and a 10-minute approval timeout.

| Budget | State at this commit |
|---|---|
| 12 steps, 60,000 tokens, 300 seconds per incident | Enforced in `handoff.py`: reserved before each call and settled against the reported usage afterwards. Exceeding one fails the job with `incident-budget-exhausted` |
| 2 identical plans | Enforced only in the scenario R replay: the third equivalent proposal stops the run |
| 30 tool calls | Not applicable: there are no tool calls |
| 3 actions per hour | Not enforced |
| Approval timeout of 10 minutes, then escalate | Not built. A merge approval expires after 30 minutes and the pull request then waits for a new approval |

- **The limits are constants in `handoff.py`, not configuration.** Changing one needs a code change.
- **The safety chain gates the release and the merge approval.** A review records its answer; the closure does not run it. See [ADR 0005](0005-safety-chain.md).
- **No local model.** There is no second hosted or local model adapter; the fallback is a person.
- **Two request shapes.** The `openai` adapter takes a role and a context packet; `rules` and `fault` take the facts of an attribution. [`docs/reasoning-port.md`](../reasoning-port.md) describes the second shape.

## Alternatives considered

- **An agent that calls tools and acts on its own findings.** It would handle open-ended investigations. It was not built: every tool is a new way for planted text to cause an action, and the checks above are simpler to prove for one request and one answer.
- **Rules only, no model.** It is deterministic and free, and the diagnosis endpoint and the time-series incidents work this way today. It was not made the only path because the challenge asks for a model in the workflow with guardrails around it.
- **Letting the model's plan carry the patch.** Rejected: a model could then write a value that no reviewed change contains.
- **Falling back from the hosted model to the rules adapter automatically.** Not done for incident jobs. The code moves to a labelled manual review instead, which keeps the author of every finding explicit.
