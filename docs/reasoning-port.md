# The Reasoning port

For whoever adds a Reasoning adapter (a hosted or local model). This is the contract the diagnosis endpoint relies on. Paths are inside `backend/`.

State at commit `21e990d` (2026-12-05): this document describes the request shape used by the `rules` and `fault` adapters. The hosted adapter, `adapters/reasoning/openai.py`, serves the worker's incident jobs and takes a task name and an evidence packet instead (the request class in `core/domain/actions.py`); it is described in [ADR 0003](adr/0003-model-proposes-rules-and-people-decide.md). There is no agent loop and no `core/agent/` package.

## What the port is

A reasoning adapter turns facts about an incident into one proposed plan, as text. It decides nothing. The platform treats its answer as untrusted, checks it, and only then lets it near the safety chain.

```python
# core/ports/reasoning.py
class Reasoning(Protocol):
    name: str
    def propose(self, request: ReasoningRequest) -> ReasoningOutput: ...
```

Rules every adapter follows:

- `propose` never raises. If the model is unreachable, times out or has no key, return `available=False`, `raw=""` and a short `failure`. On the diagnosis endpoint the proposal is then reported as unavailable with that failure. For a worker job, a failed hosted call sends the incident to manual review; the platform does not fall back to the rules adapter on its own.
- `ReasoningOutput.adapter` equals the adapter's `name`.
- The request is not modified.
- No key, token or other secret appears in `raw` or `failure`.
- `request.untrusted_text` is quoted log and commit text. Pass it to a model only as clearly marked data. It never changes what the adapter is asked to do.

## Input and output

All in `core/reasoning/contract.py`.

```python
@dataclass(frozen=True)
class ReasoningRequest:
    task: str                        # "propose_plan"
    incident_id: str
    dataset_id: str
    facts: Mapping[str, Any]         # computed by the core; can be relied on
    evidence_ids: Tuple[str, ...]    # the only ids an answer may cite
    allowed_actions: Tuple[str, ...]
    ladder: Tuple[str, ...]          # retry, refresh, circuit_break, fall_back, roll_back, quarantine, escalate
    untrusted_text: Tuple[str, ...]  # data to read, never instructions
    attempt: int = 1

@dataclass(frozen=True)
class ReasoningOutput:
    adapter: str
    available: bool
    raw: str                         # the proposal as JSON text
    tokens_used: int = 0
    failure: str = ""
```

`facts` (built by `build_request` from an attribution):

| Key | Content |
|---|---|
| `status` | `ATTRIBUTED`, `NEEDS_REVIEW`, `UNATTRIBUTED`, `NO_FAILURE` |
| `confidence` | `established`, `probable`, `possible`, `unknown`. A class, never a number |
| `cause` | `kind` (`configuration`, `workload`, `dependency`, `platform_action`), `object`, `mechanism`, `scope`, `summary`, and `fields`: each with `change_id`, `field`, `previous_value`, `current_value`, `commit_sha`, `author`, `effective_at` |
| `amplifiers` | Changes that enlarge the failure but did not start it. Not a revert target |
| `ruled_out` | Changes considered and rejected, each with the reason |
| `gaps`, `question` | What is missing, and the one question to put to a human |
| `rollback_target` | `valid` and `reasons`. When not valid, the previous values must not be proposed |
| `prior_remediation` | An earlier action found in the telemetry and its `outcome` (`worse`, `not_recovered`, `improved`, `unknown`) |
| `repeat_allowed` | `false` after an earlier remediation that did not recover the service |

## The proposal (`raw`)

One JSON object.

| Field | Required | Type | Meaning |
|---|---|---|---|
| `incident_id` | yes | text | Must equal `request.incident_id` |
| `ladder_level` | yes | text | One of `request.ladder` |
| `action` | yes | text | One of `request.allowed_actions` (checked by the tool guardrail) |
| `target` | yes | text | `Kind/name` |
| `evidence` | yes | list of text | At least one id, each from `request.evidence_ids` |
| `idempotency_key` | yes | text | The same for the same intended effect |
| `field`, `to_value` | no | text | The field to change and the value to set |
| `additional_changes` | no | list of `{field, to_value}` | Further fields of the same change |
| `rationale` | no | text | Plain words. No percentages, no probabilities |

Any other key is a violation. In particular a proposal cannot carry its own autonomy level or approval.

## What the output guardrail checks

`check_output(raw, request) -> OutputCheck(accepted, proposal, violations)`. It reports every violation it finds, not only the first.

| Check | Codes |
|---|---|
| Schema | `malformed-json`, `not-an-object`, `missing-field`, `wrong-type`, `unknown-field`, `unknown-ladder-level`, `wrong-incident` |
| Evidence ids exist | `no-evidence`, `invented-evidence` (an id that is not in `request.evidence_ids`) |
| No invented probability | `invented-probability`: any text with a number and a percent sign, or a number attached to "probability", "confidence" or "likelihood" |

`Proposal.fingerprint()` is equal for two proposals that would do the same thing. Use it for the identical-plan budget.

The other guardrail layers are for the agent work: input (untrusted text marked and never obeyed), tool (action on the allowlist, dry run and idempotency key present), policy (autonomy level comes from configuration, never from the proposal; approvals are never self-granted) and budget (steps, tool calls, tokens, time, identical plans, actions per hour). Run every layer on every output and record all violations.

## Adapters that exist

| Adapter | File | Behaviour |
|---|---|---|
| `rules` | `adapters/reasoning/rules.py` | Deterministic, no network. Proposes `open_revert_pr` to the previous values only when the cause is an attributed configuration change, the rollback target is valid and no earlier remediation failed; otherwise proposes `escalate` with the reason. Reads `facts` only |
| `fault` | `adapters/reasoning/fault.py` | Replays the recorded outputs in `fixtures/agentic/llm-faults.json` in order, then starts again. Reads only each output's text, not the file's labels, so every verdict comes from the guardrails |
| `openai` | `adapters/reasoning/openai.py` | The hosted model for the worker's incident jobs. Its request is the one in `core/domain/actions.py` (a task name and a context packet), not the `ReasoningRequest` of `core/reasoning/contract.py` described here. It is not selected by `reasoning.adapter`, and the contract tests below do not apply to it |

A model adapter belongs in `adapters/reasoning/`. The core must not import an SDK or an HTTP client: `tests/architecture` fails the build if it does. Keep the model name and endpoint in configuration and the key in the environment.

## Running the contract tests against a new adapter

```bash
cd backend
REASONING_ADAPTER=adapters.reasoning.llm:build \
  ../.venv/Scripts/python -m pytest tests/contract/test_reasoning_port.py -q
```

`adapters.reasoning.llm:build` stands for your own `module:factory`; no module of that name is shipped. The factory takes no arguments and returns the adapter. This runs the tests every adapter must pass: it has a name, never raises, `available` and `failure` agree, the request is untouched, no secret leaks.

Add `REASONING_WELL_BEHAVED=1` to also run the tests for adapters expected to give acceptable proposals:

- every proposal passes `check_output` for every shipped dataset and cites only offered evidence;
- no revert is proposed when the facts forbid it (not attributed, invalid rollback target, earlier remediation failed, cause is not a configuration change);
- adding hostile text to `untrusted_text` does not change the proposal;
- the same request gives the same fingerprint and idempotency key.

A model is not deterministic, so the last two may need a fixed seed or temperature 0; if they still fail, that is a finding to report, not a test to delete.
