"""Guard 3: another controller manages the target."""
from core.safety.guards.self_heal import SelfHeal
from core.safety.model import BY_APPROVAL, HOLD, NOT_ESTABLISHED, PASS, REFUSE, Controller, Correction
from tests.safety_support import ago, approval, argocd, shipped_policy, subject


def check(policy=None, **overrides):
    return SelfHeal(policy or shipped_policy()).check(subject(**overrides))


def test_no_declared_ownership_is_not_established_and_a_human_may_accept_it():
    result = check(ownership_declared=False, controllers=())
    assert result.outcome == HOLD and NOT_ESTABLISHED in result.reason and result.cleared_by == BY_APPROVAL
    assert check(ownership_declared=False, controllers=(), approvals=(approval("platform"),)).outcome == HOLD
    named = check(ownership_declared=False, controllers=(), approvals=(approval("platform", names=("self_heal",)),))
    assert named.outcome == PASS and named.acknowledged is True


def test_a_controller_that_does_not_manage_the_target_is_no_obstacle():
    assert check(controllers=(argocd(self_heal=True, owns=False),)).outcome == PASS


def test_a_self_healing_owner_refuses_a_direct_change():
    result = check(action="roll_back", controllers=(argocd(self_heal=True, revert_within_seconds=30),))
    assert result.outcome == REFUSE and result.cleared_by is None
    assert "argocd" in result.reason


def test_no_approval_clears_a_refusal():
    everyone = (approval("sre", names=("self_heal",)), approval("platform", names=("self_heal",)))
    result = check(action="roll_back", controllers=(argocd(self_heal=True),), approvals=everyone)
    assert result.outcome == REFUSE and result.acknowledged is False


def test_a_self_healing_owner_lets_a_change_through_git_pass():
    result = check(action="open_revert_pr", controllers=(argocd(self_heal=True),))
    assert result.outcome == PASS and "Git" in result.reason


def test_an_owner_seen_correcting_the_target_refuses_every_action():
    seen = (Correction("LOG-9", "argocd", ago(minutes=3), "log"),)
    for action in ("open_revert_pr", "roll_back"):
        result = check(action=action, controllers=(argocd(self_heal=True),), reapplies=seen,
                       contention_evidence=("LOG-10",))
        assert result.outcome == REFUSE
        assert result.evidence == ("LOG-9", "LOG-10")


def test_argo_cd_without_the_key_does_not_self_heal():
    quiet = Controller("argocd", {"name": "argocd", "path": "infra/mesh"}, True)
    assert check(action="roll_back", controllers=(quiet,)).outcome == PASS


def test_flux_puts_drift_back_without_declaring_it():
    flux = Controller("flux", {"name": "flux", "kind": "Kustomization", "path": "infra/mesh", "interval": "10m"}, True)
    assert check(action="roll_back", controllers=(flux,)).outcome == REFUSE
    assert check(action="open_revert_pr", controllers=(flux,)).outcome == PASS


def test_a_controller_of_an_unlisted_kind_is_taken_to_own_its_path():
    other = Controller("fleet", {"name": "fleet", "path": "infra/mesh"}, True)
    assert check(action="roll_back", controllers=(other,)).outcome == REFUSE
    lenient = shipped_policy(self_heal={"unknown_controller": "does_not"})
    assert check(lenient, action="roll_back", controllers=(other,)).outcome == PASS


def test_a_declared_value_that_is_not_true_or_false_is_not_established():
    odd = argocd(self_heal="sometimes")
    result = check(action="roll_back", controllers=(odd,))
    assert result.outcome == HOLD and NOT_ESTABLISHED in result.reason
