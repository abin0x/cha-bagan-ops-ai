"""Guard 6: the action touches more than the policy allows."""
from core.safety.guards.blast_radius import BlastRadius
from core.safety.model import HOLD, NOT_ESTABLISHED, PASS, REFUSE, FieldChange
from tests.safety_support import TARGET, approval, shipped_policy, subject


def check(policy=None, **overrides):
    return BlastRadius(policy or shipped_policy()).check(subject(**overrides))


def fields(count):
    return tuple(FieldChange(f"spec.f{n}", "1", f"CHG-{n}") for n in range(count))


def test_one_object_and_one_field_is_inside_the_scope():
    result = check()
    assert result.outcome == PASS and result.details == {"objects": 1, "fields": 1, "max_objects": 1, "max_fields": 3}


def test_the_field_limit_is_tested_from_both_sides():
    assert check(changes=fields(3)).outcome == PASS
    over = check(changes=fields(4))
    assert over.outcome == REFUSE and "4 fields" in over.reason


def test_the_object_limit_is_tested_from_both_sides():
    assert check(objects=(TARGET,)).outcome == PASS
    over = check(objects=(TARGET, "VirtualService/other"))
    assert over.outcome == REFUSE and "2 objects" in over.reason


def test_the_same_object_named_twice_is_one_object():
    assert check(objects=(TARGET, TARGET)).outcome == PASS


def test_the_limits_come_from_the_policy():
    wide = shipped_policy(blast_radius={"max_objects": 2, "max_fields": 5})
    assert check(wide, objects=(TARGET, "VirtualService/other"), changes=fields(5)).outcome == PASS


def test_an_action_that_names_no_field_is_not_established():
    result = check(changes=())
    assert result.outcome == HOLD and NOT_ESTABLISHED in result.reason
    unnamed = check(changes=(FieldChange("", "200", "CHG-1"),))
    assert unnamed.outcome == HOLD


def test_no_approval_widens_the_scope():
    assert check(changes=fields(4), approvals=(approval("sre"),)).outcome == REFUSE
