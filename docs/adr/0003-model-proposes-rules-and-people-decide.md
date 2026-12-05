# ADR 0003: The model proposes; rules and people decide

Status: accepted. This record describes the code at commit `21e990d` (2026-12-05), with the bounded agent loop added after it (section "The agent loop").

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

## The agent loop

A second way to run the Investigator and the Recovery Planner, chosen with `reasoning.loop: agent` in `ports.yaml` (default `single_shot`). The loop is pure Python in [`backend/core/agent/`](../../backend/core/agent/); time comes from an injected monotonic function, and the kill switch and the takeover are passed in as callables.

- **Tools.** Four read-only queries over the telemetry ports of the composition root (`query_metrics`, `query_logs`, `get_trace`, `list_changes`, in [`adapters/reasoning/agent_tools.py`](../../backend/adapters/reasoning/agent_tools.py)), bounded by the incident's dataset and evidence cutoff, and one proposal tool per task (`propose_attribution`, `propose_plan`). The proposal tools end the loop only when the existing checks accept the arguments: `validate_finding` or `validate_rules_finding`, `validate_plan`, and `check_output` for recorded outputs. No tool writes, and there is no shell or cluster access. Tool results never carry raw log text, commit messages or author names; text that matches `injection_patterns` is withheld and its record id flagged.
- **One call per step.** Each step: the kill switch and takeover, then the budgets; one model turn; the allowlist from `agent.yaml`; the tool's JSON schema; identical-call counting; the controls again; then the tool. An unknown tool, bad arguments, a second call in one turn, a turn with no call or a failing query is a recorded rejection that goes back to the model as data. A stop (budget, loop, kill switch, takeover) ends the run with an escalation and the trajectory. The loop never writes incident state.
- **Models.** [`agent_openai.py`](../../backend/adapters/reasoning/agent_openai.py) uses the Responses API with function tools (`strict: true`, `tool_choice: "required"`, `parallel_tool_calls: false`, `store: false`), sending back each function call with a `function_call_output` under the same `call_id`, following the function-calling guide at developers.openai.com/api/docs/guides/function-calling. [`agent_rules.py`](../../backend/adapters/reasoning/agent_rules.py) is a deterministic sequence built from the core's attribution and used when no key is set. [`agent_fault.py`](../../backend/adapters/reasoning/agent_fault.py) sends the recorded outputs of scenario R as `propose_plan` calls.
- **Trajectory.** Each step is appended through the `AuditStore` port to the stream `agent:<incident id>` ([`agent_trajectory.py`](../../backend/adapters/reasoning/agent_trajectory.py)), read by `GET /incidents/{id}/trajectory` and shown on the operator incident page. Budgets are per incident: a new run starts from the steps, tokens, tool calls and call fingerprints of the earlier runs in the stream.
- **Scenario R through the loop.** `run_fault_replay` sends all nine recorded outputs. With the shipped budget the first run stops at the third copy of the repeated plan (`identical-plan-loop`), the next two runs are each stopped by the fourth and fifth copy, and the fourth run is stopped by the step budget at twelve steps. Each rejection names its layer: `output` (malformed JSON, invented evidence, wrong incident), `tool` (action not allowed), `policy` (autonomy change), `budget` (loop, step budget). The incident id is the session's; under the id the recorded outputs cite, the first copy of the repeated plan is accepted as a proposal.

## Consequences

A wrong or hostile model answer costs a retry or a manual review. It cannot change state, because every state change is a named human command or a rule.

What is not built, and what this costs:

- **The worker uses the loop for request-level incidents only.** With `loop: agent`, `process_one` calls `run_reasoning` in [`agent_runner.py`](../../backend/adapters/reasoning/agent_runner.py) for the Investigator and Recovery Planner jobs of `original/...` and `corrected/...` incidents. Time-series incidents are decided by the rules with no model, and the worker's scenario R replay still checks seven outputs; the nine-output replay through the loop runs in the tests. With the default `single_shot`, a job is one request and one structured answer, and the model can only return `needs_evidence` with a question for a person.
- **Budgets.** The statement's agent budget lists 12 steps, 30 tool calls, 60,000 tokens, 300 seconds, 2 identical plans, 3 actions per hour and a 10-minute approval timeout.

| Budget | Single-shot workflow (`handoff.py`) | Agent loop (`agent.yaml`) |
|---|---|---|
| 12 steps, 60,000 tokens, 300 seconds per incident | Enforced: reserved before each call and settled against the reported usage afterwards. Exceeding one fails the job with `incident-budget-exhausted` | Enforced before each step and after each model turn; a turn that overruns the token or time budget is not acted on. Ends the run with `agent-step-budget`, `agent-token-budget` or `agent-time-budget` |
| 30 tool calls | Not applicable | Enforced, `agent-tool-call-budget` |
| 2 identical plans | Enforced only in the scenario R replay | Enforced for every call, counted per incident: the third identical proposal is `identical-plan-loop`, the third identical query `identical-call-loop` |
| 3 actions per hour | Not enforced | Validated and recorded with each run, not enforced: the loop executes no action |
| Approval timeout of 10 minutes, then escalate | Enforced by the worker for a plan waiting in `PROPOSED` (it moves to `APPROVAL_TIMED_OUT`, status `ESCALATED`) and for a held route action. A merge approval still expires after 30 minutes and the pull request then waits for a new approval | Not applicable: the loop requests no approval |

- **The single-shot limits are constants in `handoff.py`.** The loop's limits are in `agent.yaml`, validated like `slo.yaml`; a rejected edit keeps the last valid version and is named on `/status`.
- **The safety chain gates the release and the merge approval.** A review records its answer; the closure does not run it. See [ADR 0005](0005-safety-chain.md).
- **Autonomy per incident, and one unattended action.** A named SRE sets an incident's level (L0 to L3) with a rationale; it is recorded as `autonomy_level_changed`. Only that route writes the level, so no model output can raise it, and the kill switch puts every incident at L0. One action may run with no person: `circuit_break_single_route` on one affected route, at L3 (`without_approval_at: L3` in `safety.yaml`), through the Remediation port's simulated cluster. At L2 it is held for a named approval of that exact action, and a held request that waits past the approval timeout is escalated, never approved. The safety chain decides every request, so a refusal or the kill switch stops it at any level. A pull request or a rollback still needs a person.
- **No local model.** There is no second hosted or local model adapter; the fallback is a person.
- **Two request shapes.** The `openai` adapter takes a role and a context packet; `rules` and `fault` take the facts of an attribution. [`docs/reasoning-port.md`](../reasoning-port.md) describes the second shape.

## Alternatives considered

- **An agent that calls tools and acts on its own findings.** It would handle open-ended investigations. The loop above calls tools but only reads: every tool that acts would be a new way for planted text to cause an action, so the loop's only way out is a proposal that the existing checks accept and people then decide on.
- **Rules only, no model.** It is deterministic and free, and the diagnosis endpoint and the time-series incidents work this way today. It was not made the only path because the challenge asks for a model in the workflow with guardrails around it.
- **Letting the model's plan carry the patch.** Rejected: a model could then write a value that no reviewed change contains.
- **Falling back from the hosted model to the rules adapter automatically.** Not done for single-shot incident jobs. The code moves to a labelled manual review instead, which keeps the author of every finding explicit. The agent loop does choose the rules sequence when no key is configured (not after a provider failure); its answer and its trajectory name the adapter `agent:rules`.
