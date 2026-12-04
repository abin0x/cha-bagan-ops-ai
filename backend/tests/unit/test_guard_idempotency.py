"""Guard 5: the plan was already applied, is in flight, or its value was already tried."""
import pytest

from core.safety.guards.idempotency import Idempotency
from core.safety.model import PASS, REFUSE, FieldChange, PriorApplication
from tests.safety_support import ago, approval, shipped_policy, subject


def check(**overrides):
    return Idempotency(shipped_policy()).check(subject(**overrides))


def test_a_plan_seen_for_the_first_time_passes():
    assert check().outcome == PASS


def test_a_plan_that_was_applied_is_refused():
    result = check(applied_keys=frozenset({"plan-1"}))
    assert result.outcome == REFUSE and "already applied" in result.reason


def test_a_plan_in_flight_is_refused():
    result = check(in_flight_keys=frozenset({"plan-1", "plan-7"}))
    assert result.outcome == REFUSE and "in flight" in result.reason


def test_another_plans_key_is_no_obstacle():
    assert check(applied_keys=frozenset({"plan-2"}), in_flight_keys=frozenset({"plan-3"})).outcome == PASS


@pytest.mark.parametrize("outcome", ["worse", "not_recovered", "undone_by_controller", "unknown", "improved"])
def test_a_value_this_platform_already_put_on_the_target_is_not_applied_again(outcome):
    prior = (PriorApplication("ACT-1", "roll_back", "200", outcome, ago(minutes=3)),)
    result = check(prior=prior)
    assert result.outcome == REFUSE and result.evidence == ("ACT-1",)
    assert outcome.replace("_", " ") in result.reason


def test_an_earlier_action_with_a_different_value_is_no_repeat():
    prior = (PriorApplication("ACT-1", "roll_back", "150", "worse", ago(minutes=3)),)
    assert check(prior=prior).outcome == PASS


def test_any_field_of_the_plan_counts():
    plan = (FieldChange("spec.limit", "200", "CHG-1"), FieldChange("spec.queue", "1024", "CHG-2"))
    prior = (PriorApplication("ACT-1", "patch", "1024", "not_recovered", None),)
    assert check(changes=plan, prior=prior).outcome == REFUSE


def test_no_approval_clears_it():
    assert check(applied_keys=frozenset({"plan-1"}), approvals=(approval("sre"),)).outcome == REFUSE
