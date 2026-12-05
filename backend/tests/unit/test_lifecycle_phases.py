"""The running flow read on the lifecycle table: one status per phase, every move a row."""
import ast
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.domain.events import StoredEvent
from core.lifecycle import CLOSURE_WITHOUT_VERIFICATION, TRANSITIONS, WRONG_STATUS, InvalidEventStream, Status, Trigger
from core.lifecycle import phases
from core.lifecycle.phases import HOLDS, MOVES, OUTSIDE, PHASES, PhaseMoveRefused, decide, describe, replay, snapshot

BACKEND = Path(__file__).resolve().parents[2]
ROWS = {(row.source, row.trigger, row.target) for row in TRANSITIONS}
T0 = datetime(2026, 12, 3, 2, 5, tzinfo=timezone(timedelta(hours=6)))
FLOW_FILES = [BACKEND / "adapters" / "persistence" / name for name in ("handoff.py", "recovery.py", "guarded.py")]
STATE_CHANGE = "change_phase"


def move_id(pair):
    return f"{pair[0] or 'start'}->{pair[1]}"


# --- the mapping ------------------------------------------------------------------

def test_every_phase_has_exactly_one_status_or_is_stated_as_outside_the_lifecycle():
    assert all(status is None or isinstance(status, Status) for status in PHASES.values())
    assert OUTSIDE == {"NO_INCIDENT"}
    assert {phase for phase, status in PHASES.items() if status is None} == OUTSIDE


def test_the_phases_of_execution_approval_and_verification_are_the_ones_documented():
    by_status = {}
    for phase, status in PHASES.items():
        by_status.setdefault(status, set()).add(phase)
    assert by_status[Status.EXECUTING] == {"PREPARING_PR", "AWAITING_CI", "AWAITING_APPLY"}
    assert by_status[Status.AWAITING_APPROVAL] == {"PROPOSED", "AWAITING_H2"}
    assert by_status[Status.VERIFYING] == {"VERIFYING", "AWAITING_H3"}
    assert by_status[Status.RESOLVED] == {"CLOSED"}
    assert by_status[Status.ESCALATED] == {"RECOVERY_HELD", "APPROVAL_TIMED_OUT"}
    assert Status.DETECTED not in by_status, "the flow passes through DETECTED inside its first event"


def test_a_snapshot_names_the_status_and_keeps_the_phase():
    assert snapshot("AWAITING_CI") == {"status": "EXECUTING", "phase": "AWAITING_CI"}
    assert snapshot("NO_INCIDENT") == {"status": None, "phase": "NO_INCIDENT"}
    assert snapshot("A_STATE_FROM_ANOTHER_RELEASE") == {"status": None, "phase": "A_STATE_FROM_ANOTHER_RELEASE"}


# --- every declared move is made of table rows ------------------------------------

@pytest.mark.parametrize("pair", MOVES, ids=move_id)
def test_every_move_the_flow_makes_is_in_the_table(pair):
    source, target = pair
    move = decide(source, target)
    assert [step.trigger for step in move.steps] == list(MOVES[pair])
    status = Status.DETECTED if source is None else PHASES[source]
    for step in move.steps:
        assert (step.source, step.trigger, step.target) in ROWS
        assert step.source is status, "each step starts where the last one ended"
        status = step.target
    assert move.opens is (source is None)
    if target in OUTSIDE:
        assert move.steps == () and move.status is None
    else:
        assert status is PHASES[target] is move.status


def test_the_declared_moves_name_only_known_phases():
    for source, target in MOVES:
        assert source is None or source in PHASES
        assert target in PHASES
    assert {target for _, target in MOVES} | {source for source, _ in MOVES if source} == set(PHASES)


def test_a_move_without_a_trigger_stays_inside_one_status_or_leaves_the_lifecycle():
    for (source, target), triggers in MOVES.items():
        if not triggers:
            assert target in OUTSIDE or PHASES[source] is PHASES[target], (source, target)


def test_no_declared_move_enters_execution_without_a_granted_approval():
    for (source, target), triggers in MOVES.items():
        if PHASES[target] is Status.EXECUTING and (source is None or PHASES[source] is not Status.EXECUTING):
            assert triggers[-1] is Trigger.APPROVE, (source, target)


def test_a_phase_that_claims_a_verified_recovery_is_entered_by_recording_one_and_left_by_withdrawing_it():
    verified = {phase for phase, held in HOLDS.items() if "recovery_verified" in held}
    assert verified == {"AWAITING_H3"}
    for (source, target), triggers in MOVES.items():
        if target in verified:
            assert triggers[-1] is Trigger.RECORD_RECOVERY, (source, target)
        if source in verified and PHASES[target] is Status.VERIFYING:
            assert triggers == (Trigger.WITHDRAW_RECOVERY,), (source, target)
    assert [source for source, target in MOVES if target == "CLOSED"] == ["AWAITING_H3"]


# --- refusals ---------------------------------------------------------------------

def test_a_move_nobody_declared_is_refused_as_a_wrong_status():
    for source, target in [("CLOSED", "NEEDS_REVIEW"), ("NO_INCIDENT", "PLANNING"), ("INVESTIGATING", "CLOSED"),
                           ("VERIFYING", "AWAITING_APPLY"), ("AWAITING_H3", "AWAITING_APPLY"),
                           ("RECOVERY_HELD", "AWAITING_H2"), (None, "PLANNING")]:
        with pytest.raises(PhaseMoveRefused) as caught:
            decide(source, target)
        assert caught.value.code == WRONG_STATUS
        assert (caught.value.source, caught.value.target) == (source, target)


def test_an_unknown_phase_is_refused_not_guessed():
    for source, target in [("INVESTIGATING", "ALMOST_DONE"), ("ALMOST_DONE", "NEEDS_REVIEW")]:
        with pytest.raises(PhaseMoveRefused):
            decide(source, target)


def test_a_row_removed_from_the_table_refuses_the_move_that_used_it(monkeypatch):
    kept = tuple(row for row in TRANSITIONS if row.trigger is not Trigger.APPROVE)
    monkeypatch.setattr(phases, "TRANSITIONS", kept)
    with pytest.raises(PhaseMoveRefused) as caught:
        decide("PROPOSED", "PREPARING_PR")
    assert caught.value.code == WRONG_STATUS
    assert decide("PLANNING", "PROPOSED").status is Status.AWAITING_APPROVAL


def test_closing_from_a_phase_without_a_verified_recovery_is_its_own_refusal(monkeypatch):
    monkeypatch.setitem(phases.MOVES, ("VERIFYING", "CLOSED"), (Trigger.CLOSE,))
    with pytest.raises(PhaseMoveRefused) as caught:
        decide("VERIFYING", "CLOSED")
    assert caught.value.code == CLOSURE_WITHOUT_VERIFICATION
    assert decide("AWAITING_H3", "CLOSED").status is Status.RESOLVED


def test_a_plan_that_waits_too_long_for_its_release_escalates_and_is_never_approved():
    move = decide("PROPOSED", "APPROVAL_TIMED_OUT")
    assert [step.trigger for step in move.steps] == [Trigger.APPROVAL_TIMED_OUT]
    assert move.status is Status.ESCALATED
    assert not any(target == "PREPARING_PR" for source, target in MOVES if source == "APPROVAL_TIMED_OUT")
    assert not any(source == "APPROVAL_TIMED_OUT" for source, _ in MOVES), "nothing resumes it on its own"


def test_a_move_into_escalated_says_it_needs_a_reason():
    assert decide("AWAITING_CI", "RECOVERY_HELD").needs_reason
    assert decide("PROPOSED", "APPROVAL_TIMED_OUT").needs_reason
    assert not decide("PROPOSED", "PREPARING_PR").needs_reason


# --- what is stored, and reading it back ------------------------------------------

def stored(version, kind, phase, *moves):
    block = snapshot(phase)
    if moves:
        block["moves"] = list(moves)
    return StoredEvent("stream", version, kind, "someone", T0 + timedelta(seconds=version), {"lifecycle": block})


def test_a_described_move_is_plain_data_with_one_entry_per_table_row():
    assert describe(decide("AWAITING_APPLY", "AWAITING_H3")) == {
        "from_phase": "AWAITING_APPLY", "to_phase": "AWAITING_H3", "reason": "",
        "steps": [
            {"trigger": "complete_execution", "from_status": "EXECUTING", "to_status": "VERIFYING"},
            {"trigger": "record_recovery", "from_status": "VERIFYING", "to_status": "VERIFYING"},
        ],
    }
    opening = describe(decide(None, "INVESTIGATING"))
    assert opening["opened"] is True and opening["from_phase"] is None
    assert opening["steps"] == [{"trigger": "start_attribution", "from_status": "DETECTED", "to_status": "ATTRIBUTING"}]


def test_the_stored_moves_rebuild_through_the_core_reducer():
    path = [None, "INVESTIGATING", "AWAITING_REVIEW", "PLANNING", "PROPOSED", "PREPARING_PR", "AWAITING_H2",
            "AWAITING_CI", "AWAITING_APPLY", "VERIFYING", "AWAITING_H3", "VERIFYING", "AWAITING_H3", "CLOSED"]
    events = []
    for version, (source, target) in enumerate(zip(path, path[1:]), start=1):
        events.append(stored(version * 2 - 1, "moved", target, describe(decide(source, target))))
        events.append(stored(version * 2, "nothing-moved", target))
        incident, phase = replay("INC-SYNTHETIC-1", events)
        assert phase == target and incident.status is PHASES[target]
    assert incident.status is Status.RESOLVED and incident.closure is not None
    assert [event.sequence for event in incident.history] == list(range(1, len(incident.history) + 1))


def test_a_reviewed_finding_that_rests_without_a_plan_can_still_be_planned():
    move = decide("REVIEWED", "PLANNING")
    assert [step.trigger for step in move.steps] == [Trigger.START_PLANNING] and not move.needs_reason
    path = [None, "INVESTIGATING", "AWAITING_REVIEW", "REVIEWED", "PLANNING", "PROPOSED"]
    events = [stored(version, "moved", target, describe(decide(source, target)))
              for version, (source, target) in enumerate(zip(path, path[1:]), start=1)]
    incident, phase = replay("INC-SYNTHETIC-6", events)
    assert (incident.status, phase) == (Status.AWAITING_APPROVAL, "PROPOSED")
    assert [event.trigger for event in incident.history[1:]] == [
        "start_attribution", "attribute_cause", "start_planning", "request_approval"]


def test_an_escalated_stream_rebuilds_with_its_reason():
    events = [stored(1, "queued", "INVESTIGATING", describe(decide(None, "INVESTIGATING"))),
              stored(2, "found", "AWAITING_REVIEW", describe(decide("INVESTIGATING", "AWAITING_REVIEW"))),
              stored(3, "reviewed", "PLANNING", describe(decide("AWAITING_REVIEW", "PLANNING"))),
              stored(4, "proposed", "PROPOSED", describe(decide("PLANNING", "PROPOSED"))),
              stored(5, "held", "RECOVERY_HELD", describe(decide("PROPOSED", "PREPARING_PR")),
                     describe(decide("PREPARING_PR", "RECOVERY_HELD"), "target-missing"))]
    incident, phase = replay("INC-SYNTHETIC-2", events)
    assert (incident.status, phase) == (Status.ESCALATED, "RECOVERY_HELD")
    assert incident.history[-1].reason == "target-missing"


def test_an_investigation_that_found_no_incident_leaves_the_stream_where_attribution_stopped():
    events = [stored(1, "queued", "INVESTIGATING", describe(decide(None, "INVESTIGATING"))),
              stored(2, "finished", "NO_INCIDENT", describe(decide("INVESTIGATING", "NO_INCIDENT")))]
    incident, phase = replay("INC-SYNTHETIC-3", events)
    assert phase == "NO_INCIDENT" and snapshot(phase)["status"] is None
    assert incident.status is Status.ATTRIBUTING, "no status says not-an-incident, so none is recorded"


def test_a_stream_with_no_lifecycle_record_or_a_forged_step_does_not_rebuild():
    with pytest.raises(InvalidEventStream):
        replay("INC-SYNTHETIC-4", [stored(1, "from-an-older-release", "PLANNING")])
    forged = {"from_phase": "INVESTIGATING", "to_phase": "CLOSED", "reason": "",
              "steps": [{"trigger": "close", "from_status": "ATTRIBUTING", "to_status": "RESOLVED"}]}
    with pytest.raises(InvalidEventStream):
        replay("INC-SYNTHETIC-5", [stored(1, "queued", "INVESTIGATING", describe(decide(None, "INVESTIGATING"))),
                                   stored(2, "forged", "CLOSED", forged)])


# --- the flow assigns its state in one place --------------------------------------

def trees():
    """The code that can reach an incident row: the persistence package and whatever imports it."""
    for folder in ("adapters", "entrypoints"):
        for path in sorted((BACKEND / folder).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            if "persistence" in path.parts or "adapters.persistence" in text:
                yield path, ast.parse(text)


def enclosing_functions(tree):
    """node -> name of the outermost function that contains it."""
    owner = {}
    for function in ast.walk(tree):
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for node in ast.walk(function):
                if node is not function:
                    owner.setdefault(node, function.name)
    return owner


def state_writes(tree):
    """Every place that stores to a `.state` attribute or passes `state=` to a row."""
    owner = enclosing_functions(tree)
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        for target in targets:
            for part in ast.walk(target):
                if isinstance(part, ast.Attribute) and part.attr == "state":
                    yield node.lineno, owner.get(node)
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            row_call = name in {"create", "update", "get_or_create", "update_or_create", "bulk_create", "HandoffIncident"}
            if row_call and any(keyword.arg == "state" for keyword in node.keywords):
                yield node.lineno, owner.get(node)
            if name == "setattr" and len(node.args) > 1 and getattr(node.args[1], "value", None) == "state":
                yield node.lineno, owner.get(node)


def test_no_state_is_assigned_outside_the_one_function():
    offenders = [(str(path.relative_to(BACKEND)), line) for path, tree in trees()
                 for line, function in state_writes(tree) if function != STATE_CHANGE]
    assert offenders == [], "assign the running state through change_phase, which asks the lifecycle table"
    definitions = [path.name for path, tree in trees() for node in ast.walk(tree)
                   if isinstance(node, ast.FunctionDef) and node.name == STATE_CHANGE]
    assert definitions == ["handoff.py"], "there is one such function"


def test_the_check_sees_an_assignment_a_keyword_and_a_setattr():
    sample = ast.parse(
        "def change_phase(incident, target):\n    incident.state = target\n"
        "def elsewhere(incident, rows):\n    incident.state = 'CLOSED'\n"
        "    rows.update(state='CLOSED')\n    setattr(incident, 'state', 'CLOSED')\n"
        "    metric('revisions', 1, state='matching')\n"
    )
    assert list(state_writes(sample)) == [(2, "change_phase"), (4, "elsewhere"), (5, "elsewhere"), (6, "elsewhere")]


def test_every_state_the_flow_names_is_a_known_phase():
    """The flow files write their states in capitals and nothing else that way, so every
    such string must be a phase of the mapping, and every phase must be in use."""
    named = set()
    for path in FLOW_FILES:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{3,}", node.value):
                named.add(node.value)
    assert named == set(PHASES), sorted(named ^ set(PHASES))
