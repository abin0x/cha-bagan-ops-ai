from datetime import datetime, timedelta, timezone

import pytest

from adapters.fixtures.evidence import build_packet
from core.usecases.recovery import verify_recovery


@pytest.mark.parametrize("dataset", ["advanced/scenario-J", "advanced/scenario-M"])
def test_affected_merchant_has_its_own_measured_denominator(dataset, settings):
    settings.MERCHANT_SLO_POLICIES = {}
    packet = build_packet(dataset)
    [merchant] = packet["merchant_impact"]
    assert merchant["merchant"] == "M-1007"
    assert 0 < merchant["eligible"] == merchant["failed"] < packet["impact"]["eligible"]
    assert merchant["coverage"] == 0.8
    assert merchant["policy_status"] == "policy-not-configured"
    assert set(merchant["source_ids"]) <= {row["id"] for row in packet["evidence"]}
    attribution = packet["diagnosis"]["attribution"]
    if dataset.endswith("J"):
        assert attribution["status"] == "WITHIN_OBJECTIVE"
    else:
        assert attribution["prior_remediation"]["outcome"] == "not_recovered"
        assert attribution["repeat_allowed"] is False


@pytest.mark.parametrize("merchant", [None, {"eligible": 2, "failed": 0, "overflow": 0},
                                      {"eligible": 1500, "failed": 0, "overflow": 0}])
def test_missing_sparse_or_inconsistent_merchant_proof_blocks_closure(merchant):
    start = datetime(2026, 12, 5, tzinfo=timezone.utc)
    applied = {"observed_at": start.isoformat(), "revision": "head", "cause_removed": True}
    samples = [{"scope": "service", "window_start": (start + timedelta(minutes=n)).isoformat(),
                "window_end": (start + timedelta(minutes=n+1)).isoformat(), "revision": "head",
                "eligible": 1000, "failed": 0, "overflow": 0,
                "merchants": {"shop": merchant} if merchant else {}} for n in range(5)]
    impact = {"failed": 20, "eligible": 1000, "objective": 0.999}
    end = start + timedelta(minutes=5)
    assert verify_recovery(impact, "service", applied, samples, end)["status"] == "verified"
    result = verify_recovery(impact, "service", applied, samples, end, merchants=["shop"])
    assert result["status"] == "insufficient-coverage" and result["proof"] == [] and result["failed_scopes"] == []


def test_merchant_policy_binds_its_own_objective_and_five_minute_exposure():
    start = datetime(2026, 12, 5, tzinfo=timezone.utc)
    applied = {"observed_at": start.isoformat(), "revision": "head", "cause_removed": True}
    impact = {"failed": 30, "eligible": 1000, "objective": 0.99}
    samples = [{"scope": "service", "window_start": (start + timedelta(minutes=n)).isoformat(),
                "window_end": (start + timedelta(minutes=n+1)).isoformat(), "revision": "head",
                "eligible": 1000, "failed": 1, "overflow": 0,
                "merchants": {"shop": {"eligible": 100, "failed": 1, "overflow": 0}}} for n in range(5)]

    def check(rows, objective, minimum):
        return verify_recovery(impact, "service", applied, rows, start + timedelta(minutes=len(rows)), merchants=["shop"],
                               merchant_policies={"shop": {"objective": objective, "min_eligible": minimum}})

    assert check(samples, 0.99, 500)["status"] == "verified"
    assert check(samples, 0.99, 501)["status"] == "insufficient-coverage"
    assert check(samples[:1], 0.999, 300)["failed_scopes"] == []
    assert check(samples[:3], 0.999, 300)["failed_scopes"] == ["shop"]
    for sample in samples:
        sample["merchants"]["shop"].update(eligible=150)
    assert check(samples, 0.99, 710)["status"] == "verified"
    last = dict(samples[-1], window_start=samples[-1]["window_end"], window_end=(start + timedelta(minutes=6)).isoformat(),
                merchants={"shop": {"eligible": 100, "failed": 1, "overflow": 0}})
    assert check([*samples, last], 0.99, 710)["status"] == "insufficient-coverage"
