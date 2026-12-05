"""The safety chain over the shipped datasets: which guard decides and what follows.

The expectations are stated per dataset here, in the test, from the behaviour the
acceptance cases describe. Nothing in the platform reads a scenario name."""
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import timedelta

import pytest

from adapters.clock.clocks import FixtureClock
from adapters.config.mechanisms_file import load_mechanisms
from adapters.fixtures.catalog import FixtureCatalog
from adapters.fixtures.part1 import Part1Fixtures
from adapters.fixtures.part2 import Part2Fixtures
from core.safety.facts import Runtime
from core.safety.model import HOLD, PASS, REFUSE, Approval
from core.usecases.diagnose import diagnosis_snapshot
from core.usecases.safety import assess
from tests.conftest import FIXTURES, ROOT
from tests.safety_support import shipped_policy

SKEW = timedelta(minutes=5)

# scenario -> (chain run, deciding guard, outcome, resulting status)
PART_ONE = {
    "A": (True, "human_recency", "hold", "AWAITING_APPROVAL"),
    "B": (True, "self_heal", "hold", "AWAITING_APPROVAL"),
    "C": (True, "human_recency", "hold", "AWAITING_APPROVAL"),
    "D": (False, None, "no_action", "ESCALATED"),
    "E": (False, None, "no_action", "ESCALATED"),
    "F": (True, "human_recency", "hold", "AWAITING_APPROVAL"),
    "G": (True, "self_heal", "refuse", "ESCALATED"),
    "H": (False, "rollback_target", "refuse", "ESCALATED"),
}
PART_ONE_CASES = [(f"{group}/scenario-{letter}", *PART_ONE[letter]) for group in ("original", "corrected") for letter in PART_ONE]

PART_TWO = {
    "advanced/scenario-I": (True, "approval", "hold", "AWAITING_APPROVAL"),
    "advanced/scenario-J": (False, None, "not_applicable", None),
    "advanced/scenario-K": (False, None, "no_action", "NEEDS_REVIEW"),
    "advanced/scenario-L": (False, None, "no_action", "ESCALATED"),
    "advanced/scenario-M": (False, None, "no_action", "NEEDS_REVIEW"),
    "advanced/scenario-N": (False, None, "no_action", "NEEDS_REVIEW"),
    "advanced/scenario-O": (True, "approval", "hold", "AWAITING_APPROVAL"),
    "advanced/scenario-P": (False, None, "no_action", "NEEDS_REVIEW"),
    "advanced/scenario-Q": (True, "approval", "hold", "AWAITING_APPROVAL"),
    "variants/gitops-flux-slow": (True, "self_heal", "refuse", "ESCALATED"),
    "variants/gitops-revert-conflict": (True, "emergency", "hold", "AWAITING_APPROVAL"),
    "variants/gitops-sync-window": (True, "sync_window", "hold", "AWAITING_APPROVAL"),
    "variants/http2": (True, "approval", "hold", "AWAITING_APPROVAL"),
    "variants/stats-missing": (True, "approval", "hold", "AWAITING_APPROVAL"),
}


@pytest.fixture(scope="module")
def table():
    return load_mechanisms(ROOT / "config" / "mechanisms.yaml")


@pytest.fixture(scope="module")
def safety_policy():
    return shipped_policy()


def decide(source, slo_policy, table, safety_policy, dataset_id, runtime=Runtime(), action=None):
    clock = FixtureClock(source.describe(dataset_id).decision_time)
    bundle, result = diagnosis_snapshot(source, source, source, source, clock, slo_policy, table, dataset_id, SKEW)
    return assess(bundle, result, safety_policy, table, runtime, action)


@pytest.fixture(scope="module")
def shipped():
    return FixtureCatalog([Part1Fixtures(FIXTURES), Part2Fixtures(FIXTURES)])


@pytest.fixture(scope="module")
def snapshots():
    """One diagnosis per shipped dataset for the module: the moment's facts and the action
    change what the chain answers, never what the diagnosis found."""
    return {}


@pytest.fixture
def run(shipped, policy, table, safety_policy, snapshots):
    def go(dataset_id, runtime=Runtime(), action=None, using=None):
        if dataset_id not in snapshots:
            clock = FixtureClock(shipped.describe(dataset_id).decision_time)
            snapshots[dataset_id] = diagnosis_snapshot(shipped, shipped, shipped, shipped, clock, policy, table,
                                                       dataset_id, SKEW)
        bundle, result = snapshots[dataset_id]
        return assess(bundle, result, using or safety_policy, table, runtime, action)

    return go


def acknowledging(*names, role="platform", who="p.eng@example.org"):
    """The moment's facts when a named human releases the action and names these holds."""
    return Runtime(approvals=(Approval(who, role, acknowledged=tuple(names)),))


ALL_HOLDS = ("human_recency", "emergency", "self_heal", "sync_window", "idempotency", "blast_radius", "autonomy")


def summary(assessment):
    return (assessment.chain_run, assessment.deciding_guard, assessment.outcome, assessment.status)


@pytest.mark.parametrize("dataset_id, chain_run, guard, outcome, status", PART_ONE_CASES)
def test_part_one_deciding_guard_and_status(run, dataset_id, chain_run, guard, outcome, status):
    assert summary(run(dataset_id)) == (chain_run, guard, outcome, status)


@pytest.mark.parametrize("dataset_id", sorted(PART_TWO))
def test_part_two_deciding_guard_and_status(run, dataset_id):
    assert summary(run(dataset_id)) == PART_TWO[dataset_id]


def test_every_shipped_dataset_gets_an_answer_and_eight_results_when_the_chain_runs(run, shipped):
    for dataset_id in shipped.datasets():
        assessment = run(dataset_id)
        assert len(assessment.results) == (8 if assessment.chain_run else 0), dataset_id
        assert assessment.reason and "\n" not in assessment.reason, dataset_id
        if assessment.chain_run:
            assert all(r.reason and "\n" not in r.reason for r in assessment.results), dataset_id


@pytest.mark.parametrize("group", ["original", "corrected"])
def test_a_plan_is_proposed_needs_an_L1_approval_and_nothing_is_executable(run, safety_policy, group):
    assessment = run(f"{group}/scenario-A")
    assert assessment.offered and assessment.subject.action == "open_revert_pr"
    assert safety_policy.action(assessment.subject.action).level == "L1"
    by_name = {r.guard: r for r in assessment.results}
    assert by_name["approval"].outcome == HOLD and by_name["autonomy"].outcome == PASS
    assert assessment.outcome != "proceed" and assessment.status == "AWAITING_APPROVAL"
    assert assessment.error_code == "recent-human-change"


@pytest.mark.parametrize("group, age", [("original", 25), ("corrected", 25)])
def test_c_a_human_changed_the_limiter_twenty_five_minutes_before(run, group, age):
    held = {r.guard: r for r in run(f"{group}/scenario-C").results}["human_recency"]
    assert held.outcome == HOLD and held.details["age_minutes"] == age
    assert held.details["age_from"] == "committed_at"


@pytest.mark.parametrize("group, age", [("original", 22), ("corrected", 21)])
def test_f_the_emergency_change_is_proposed_not_executed_and_the_record_says_why(run, group, age):
    assessment = run(f"{group}/scenario-F")
    by_name = {r.guard: r for r in assessment.results}
    recency, emergency = by_name["human_recency"], by_name["emergency"]
    assert assessment.offered and assessment.status == "AWAITING_APPROVAL"
    assert recency.outcome == HOLD and emergency.outcome == HOLD
    # The principal, the age of the change and the reason are all on the record.
    assert recency.details["principal"].startswith("tanvir.ahmed") and recency.details["age_minutes"] == age
    assert "minutes before the decision" in recency.reason
    assert "declared emergency" in emergency.reason and emergency.evidence


@pytest.mark.parametrize("group, age", [("original", 34), ("corrected", 33)])
def test_g_recency_passes_and_the_self_healing_controller_refuses(run, group, age):
    assessment = run(f"{group}/scenario-G")
    by_name = {r.guard: r for r in assessment.results}
    assert by_name["human_recency"].outcome == PASS and by_name["human_recency"].details["age_minutes"] == age
    conflict = by_name["self_heal"]
    assert conflict.outcome == REFUSE and conflict.cleared_by is None
    # Both sides of the contention are cited: the controller's correction and this platform's own change.
    assert len(conflict.evidence) >= 2
    assert (assessment.status, assessment.error_code) == ("ESCALATED", "controller-conflict")


@pytest.mark.parametrize("group", ["original", "corrected"])
def test_g_no_approval_clears_the_conflict_and_a_direct_change_is_refused_too(run, group):
    refused = run(f"{group}/scenario-G", acknowledging(*ALL_HOLDS))
    assert summary(refused) == (True, "self_heal", "refuse", "ESCALATED")
    assert refused.error_code == "controller-conflict" and refused.clearable_holds == ()
    assert not any(r.acknowledged for r in refused.results)
    assert summary(run(f"{group}/scenario-G", action="roll_back")) == (True, "self_heal", "refuse", "ESCALATED")


@pytest.mark.parametrize("group", ["original", "corrected"])
def test_h_the_rollback_target_is_refused_before_the_chain_and_never_offered(run, group):
    assessment = run(f"{group}/scenario-H")
    assert not assessment.offered and not assessment.chain_run and assessment.results == ()
    assert assessment.target_check.outcome == REFUSE and "lowest legal value" in assessment.target_check.reason
    assert (assessment.status, assessment.error_code) == ("ESCALATED", "invalid-rollback-target")
    assert summary(run(f"{group}/scenario-H", acknowledging(*ALL_HOLDS))) == (False, "rollback_target", "refuse", "ESCALATED")


@pytest.mark.parametrize("dataset_id", ["original/scenario-D", "corrected/scenario-D", "original/scenario-E", "corrected/scenario-E"])
def test_d_and_e_have_no_revert_candidate_and_escalate_with_the_reason(run, dataset_id):
    assessment = run(dataset_id)
    assert assessment.subject is None and not assessment.chain_run and not assessment.offered
    assert assessment.status == "ESCALATED" and "no configuration change to revert" in assessment.reason


def test_the_kill_switch_reports_L0_and_holds_every_action(run, shipped):
    stopped = Runtime(kill_switch=True, approvals=(Approval("oncall@example.org", "sre", acknowledged=ALL_HOLDS),))
    seen = 0
    for dataset_id in shipped.datasets():
        for action in ("open_revert_pr", "roll_back"):
            assessment = run(dataset_id, stopped, action)
            if not assessment.chain_run:
                continue
            seen += 1
            autonomy = {r.guard: r for r in assessment.results}["autonomy"]
            assert autonomy.outcome == HOLD and autonomy.details["current"] == "L0", (dataset_id, action)
            assert assessment.level == "L0" and assessment.outcome != "proceed", (dataset_id, action)
    assert seen >= 20


def test_case_a_proceeds_only_when_every_hold_is_acknowledged_by_name(run):
    dataset = "corrected/scenario-A"
    plain = run(dataset)
    assert [r.guard for r in plain.clearable_holds] == ["human_recency", "self_heal"]

    # A release that names nothing is an approval and no more: the first hold still decides.
    unnamed = run(dataset, acknowledging())
    assert (unnamed.deciding_guard, unnamed.outcome, unnamed.error_code) == ("human_recency", "hold", "recent-human-change")
    recency = {r.guard: r for r in unnamed.results}["human_recency"]
    assert recency.details["principal"].startswith("farhana.akter") and recency.details["age_minutes"] == 9

    partly = run(dataset, acknowledging("human_recency"))
    assert (partly.deciding_guard, partly.error_code) == ("self_heal", "ownership-not-established")

    done = run(dataset, acknowledging("human_recency", "self_heal"))
    assert summary(done) == (True, None, "proceed", "EXECUTING")
    cleared = {r.guard: r.details for r in done.results if r.acknowledged}
    assert set(cleared) == {"human_recency", "self_heal"}
    assert all(d["acknowledged_by"] == "p.eng@example.org" and d["acknowledged_role"] == "platform" for d in cleared.values())
    assert {r.guard: r for r in done.results}["approval"].details["approved_by"] == "p.eng@example.org"

    # A role outside cleared_by acknowledges nothing.
    assert run(dataset, acknowledging("human_recency", "self_heal", role="owner")).deciding_guard == "human_recency"


@pytest.mark.parametrize("group", ["original", "corrected"])
def test_f_needs_the_recent_change_and_the_emergency_acknowledged_each_by_name(run, group):
    dataset = f"{group}/scenario-F"
    assert [r.guard for r in run(dataset).clearable_holds] == ["human_recency", "emergency", "self_heal"]

    only_recency = run(dataset, acknowledging("human_recency"))
    assert (only_recency.deciding_guard, only_recency.outcome, only_recency.error_code) == ("emergency", "hold", "emergency-change")
    emergency = {r.guard: r for r in only_recency.results}["emergency"]
    assert "EMERGENCY-" in emergency.details["declaration"] and emergency.details["principal"].startswith("tanvir.ahmed")

    only_emergency = run(dataset, acknowledging("emergency"))
    assert (only_emergency.deciding_guard, only_emergency.error_code) == ("human_recency", "recent-human-change")

    done = run(dataset, acknowledging("human_recency", "emergency", "self_heal"))
    assert summary(done) == (True, None, "proceed", "EXECUTING")
    assert [r.guard for r in done.results if r.acknowledged] == ["human_recency", "emergency", "self_heal"]


def test_an_acknowledgement_does_not_end_a_window_or_a_refusal(run):
    window = run("variants/gitops-sync-window", acknowledging(*ALL_HOLDS))
    assert (window.deciding_guard, window.outcome, window.error_code) == ("sync_window", "hold", "sync-window")
    flux = run("variants/gitops-flux-slow", acknowledging(*ALL_HOLDS))
    assert (flux.deciding_guard, flux.outcome) == ("self_heal", "refuse")
    assert {r.guard: r.outcome for r in flux.results}["idempotency"] == "refuse"


def test_the_thirty_minute_line_on_a_shipped_change(run, safety_policy):
    # One shipped change is exactly thirty minutes old at the decision.
    recency = {r.guard: r for r in run("advanced/scenario-I").results}["human_recency"]
    assert recency.details["age_minutes"] == 30 and recency.outcome == PASS
    strict = replace(safety_policy, recency_at_exactly_window="hold")
    assert summary(run("advanced/scenario-I", using=strict))[:3] == (True, "human_recency", "hold")


def test_a_merged_bot_commit_answers_to_the_person_who_merged_it(shipped, policy, table, safety_policy):
    from core.safety.facts import classify

    assert classify("ci-bot@kolapata.example", safety_policy, ("cha-bagan-ops",)) == "bot"
    assert classify("cha-bagan-ops-bot@kolapata.example", safety_policy, ("cha-bagan-ops",)) == "platform"
    assert classify("system:serviceaccount:payments:payments-api", safety_policy, ("cha-bagan-ops",)) == "bot"
    assert classify("someone.new@kolapata.example", safety_policy, ("cha-bagan-ops",)) == "human"
    assert classify(None, safety_policy, ("cha-bagan-ops",)) == "human"


@pytest.mark.slow
def test_a_regenerated_seed_gives_the_same_decisions(tmp_path, policy, table, safety_policy, shipped):
    out = tmp_path / "regenerated"
    subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools" / "make_fixtures.py"), "--seed", "424242", "--out", str(out)],
        check=True, capture_output=True, cwd=tmp_path,
    )
    for listing in out.rglob("index.json"):
        listing.unlink()
    shutil.rmtree(out / "agentic", ignore_errors=True)
    fresh = FixtureCatalog([Part1Fixtures(out), Part2Fixtures(out)])
    assert sorted(fresh.datasets()) == sorted(shipped.datasets())
    compared = 0
    for dataset_id in fresh.datasets():
        before = decide(shipped, policy, table, safety_policy, dataset_id)
        after = decide(fresh, policy, table, safety_policy, dataset_id)
        assert summary(after) == summary(before), dataset_id
        assert [(r.guard, r.outcome) for r in after.results] == [(r.guard, r.outcome) for r in before.results], dataset_id
        compared += 1
    assert compared >= 30
