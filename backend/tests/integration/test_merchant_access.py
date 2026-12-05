from copy import deepcopy

import pytest
from django.contrib.auth.models import Group, User

from adapters.persistence import handoff
from adapters.persistence.event_store import PostgresAuditStore
from adapters.persistence.models import HandoffIncident
from core.lifecycle.phases import replay, status_of
from tests.integration.test_investigator_handoff import command, signed_in


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]


def test_merchant_reads_only_linked_cohort_and_own_receipts_across_role_changes(settings):
    settings.MERCHANT_SLO_POLICIES = {"payments-api": {"M-1007": {"objective": 0.99, "min_eligible": 10, "min_coverage": 0.8}}}
    client = signed_in("merchant-duty", "sre")
    parent = command(client, "/incidents", "service-start", dataset_id="advanced/scenario-J").json()["id"]
    assert handoff.process_one(incident_id=parent)
    service = client.get(f"/incidents/{parent}").json()
    assert service["state"] == "NO_INCIDENT"
    child = service["merchant_investigations"][0]["incident_id"]
    assert handoff.process_one(incident_id=child)
    current = client.get(f"/incidents/{child}").json()
    rebuilt, phase = replay(child, PostgresAuditStore().load(child))
    assert phase == current["state"] == "NEEDS_REVIEW"
    assert rebuilt.status is status_of(phase)
    decision = {"finding_revision": current["finding_revision"], "evidence_digest": current["evidence_digest"],
                "rationale": "Internal review notes", "decision": "decline"}
    assert command(client, f"/incidents/{child}/attribution", "child-review", **decision).status_code == 202

    # Populate another merchant of the same service and both merchants on another service.
    original = HandoffIncident.objects.get(pk=child)
    def another_case(service, merchant):
        packet = deepcopy(original.packet)
        packet["scope"] = service
        packet["investigation_scope"].update(service=service, merchant=merchant)
        packet["merchant_impact"][0]["merchant"] = merchant
        for row in packet["evidence"]:
            if row["kind"] == "metric":
                row["labels"]["merchant"] = merchant
        return str(HandoffIncident.objects.create(scope=service, packet=packet, dataset_id=original.dataset_id,
                   priority="P2", state="NEEDS_REVIEW", evidence_digest=handoff._digest(packet)).pk)

    sibling = another_case("payments-api", "M-2048")
    wrong_service = another_case("refund-api", "M-1007")
    second_grant = another_case("refund-api", "M-2048")
    owned = another_case("ledger-service", "M-2048")

    user = User.objects.get(username="merchant-duty")
    def permissions(*names):
        user.groups.set([Group.objects.get_or_create(name=name)[0] for name in names])
    def visible():
        result = client.get("/incidents").json()
        return {row["id"] for row in result["items"]}

    permissions("merchant:payments-api:M-1007")
    assert visible() == {child}
    response = client.get(f"/incidents/{child}")
    projection = response.json()
    assert set(projection) == {"id", "scope", "investigation_scope", "state", "cutoff", "impact", "merchant_readonly",
                               "merchant_impact", "evidence"}
    assert {row["id"] for row in projection["evidence"]} == {"SER-008", "SER-009"}
    assert projection["impact"]["failed"] == projection["impact"]["eligible"] == 13
    for target in (parent, sibling, wrong_service, second_grant, owned):
        assert client.get(f"/incidents/{target}").status_code == 404
        assert client.get(f"/operator/{target}").status_code == 404
    for path in ("/operator", f"/operator/{child}"):
        page = client.get(path)
        assert page.status_code == 200 and b"M-1007" in page.content
        for secret in (parent, "Internal review notes", "M-2048", "Platform kill switch", "Correct the finding",
                       "Open recovery PR", "Start an investigation", "advanced/scenario-J"):
            assert secret.encode() not in page.content
    assert command(client, "/incidents", "cannot-start", dataset_id="advanced/scenario-J").status_code == 403
    for suffix in ("attribution", "actions", "approvals", "verification", "closure", "takeover"):
        assert command(client, f"/incidents/{child}/{suffix}", "no-rights", **decision).status_code == 403
        assert command(client, f"/operator/{child}/{suffix}", "no-rights", **decision).status_code == 403
    assert client.get("/commands/service-start", {"include_attempts": "1"}).status_code == 404
    own_receipt = client.get("/commands/child-review", {"include_attempts": "1"}).json()
    assert own_receipt["incident_id"] == child and set(own_receipt) == {"key", "incident_id", "status", "accepted_at"}
    other = signed_in("other-merchant-reader", "merchant:payments-api:M-1007")
    assert other.get("/commands/child-review").status_code == 404

    permissions("merchant:payments-api:M-1007", "merchant:refund-api:M-2048", "owner:ledger-service")
    assert visible() == {child, second_grant, owned}
    assert client.get(f"/incidents/{second_grant}").json()["merchant_readonly"]
    assert "operator" in client.get(f"/incidents/{owned}").json()
    assert command(client, f"/incidents/{child}/attribution", "cross-scope", **decision).status_code == 404
    permissions("merchant:payments-api:M-1007", "owner:payments-api")
    assert visible() == {parent, child, sibling}
    assert "history" in client.get(f"/incidents/{child}").json()
    permissions("platform", "merchant:payments-api:M-1007")
    assert visible() == {parent, child, sibling, wrong_service, second_grant, owned}
    assert "history" in client.get(f"/incidents/{parent}").json()
    permissions("merchant:payments-api:*", "merchant::M-1007")
    assert client.get("/incidents").status_code == 403
