"""Contract of the Remediation port, run against the simulated cluster with an in-memory store.

Every write supports a dry run and is idempotent: the same idempotency key changes the
target once. Every result says it is simulated, because no cluster is behind it.
"""
import pytest

from adapters.remediation.simulated import ACTIONS, MemoryRouteStore, SimulatedRouteControl
from core.domain.actions import ActionCommand, ActionResult
from core.ports.remediation import Remediation

ACTION = "circuit_break_single_route"
TARGET = "route/some-service /some/path"
OTHER = "route/some-service /another/path"


@pytest.fixture
def port() -> Remediation:
    return SimulatedRouteControl(MemoryRouteStore())


def command(key="effect-1", target=TARGET, dry_run=False, action=ACTION):
    return ActionCommand(action, target, key, {"route": target.split(" ", 1)[1]}, dry_run=dry_run)


def test_the_port_methods_are_implemented(port):
    for name in ("current_state", "execute", "undo"):
        assert callable(getattr(port, name))


def test_a_dry_run_reports_the_change_and_changes_nothing(port):
    before = dict(port.current_state(TARGET))
    result = port.execute(command(dry_run=True))
    assert isinstance(result, ActionResult)
    assert (result.applied, result.replayed) == (False, False)
    field, value, _ = ACTIONS[ACTION]
    assert result.before == before and result.after == {**before, field: value}
    assert dict(port.current_state(TARGET)) == before
    again = port.execute(command())
    assert again.applied and not again.replayed, "a dry run does not use up the key"


def test_the_same_key_twice_changes_the_state_once(port):
    first = port.execute(command())
    second = port.execute(command())
    assert (first.applied, first.replayed) == (True, False)
    assert (second.applied, second.replayed) == (False, True)
    assert second.before == first.before and second.after == first.after
    field, value, _ = ACTIONS[ACTION]
    assert port.current_state(TARGET)[field] == value
    assert dict(port.current_state(OTHER))[field] != value, "only the named target changes"


def test_undo_restores_the_state_before_the_action(port):
    before = dict(port.current_state(TARGET))
    port.execute(command())
    undone = port.undo(command())
    assert undone.applied and dict(port.current_state(TARGET)) == before
    repeated = port.undo(command())
    assert repeated.replayed and not repeated.applied, "the undo is idempotent too"


def test_every_result_and_state_says_it_is_simulated(port):
    results = [port.execute(command(dry_run=True)), port.execute(command()), port.execute(command()),
               port.undo(command())]
    for result in results:
        assert "simulated" in result.detail
        assert result.before["simulated"] is True and result.after["simulated"] is True
    assert port.current_state(TARGET)["simulated"] is True


def test_an_unknown_action_raises_and_changes_nothing(port):
    before = dict(port.current_state(TARGET))
    with pytest.raises(ValueError):
        port.execute(command(action="scale_to_zero"))
    with pytest.raises(ValueError):
        port.execute(command(action="scale_to_zero", dry_run=True))
    assert dict(port.current_state(TARGET)) == before


def test_a_command_without_an_idempotency_key_cannot_be_made():
    with pytest.raises(ValueError):
        ActionCommand(ACTION, TARGET, "")
