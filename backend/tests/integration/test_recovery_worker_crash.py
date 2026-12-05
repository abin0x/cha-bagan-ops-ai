"""A terminated worker recovers the PR and merge already written to local Git."""
import os
import subprocess
import sys
import time

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from adapters.persistence import recovery
from adapters.persistence.models import ControlledRecovery
from adapters.remediation.local_git import MAIN, LocalGitRecovery, _git, _resolve
from tests.conftest import ROOT
from tests.integration.test_controlled_recovery import h2_body
from tests.integration.test_investigator_handoff import command, provider_wire, signed_in, start


pytestmark = [pytest.mark.db, pytest.mark.django_db(transaction=True)]

CRASH_WORKER = """
import os
from datetime import timedelta
from adapters.persistence import recovery
from adapters.remediation.local_git import LocalGitRecovery

class InterruptedTarget(LocalGitRecovery):
    def open_pull_request(self, *args, **kwargs):
        result = super().open_pull_request(*args, **kwargs)
        if os.environ['FAILOVER_TEST_STAGE'] == 'open':
            os._exit(92)
        return result

    def merge(self, *args, **kwargs):
        result = super().merge(*args, **kwargs)
        if os.environ['FAILOVER_TEST_STAGE'] == 'merge':
            os._exit(92)
        return result

recovery.LEASE_DURATION = timedelta(seconds=3)
recovery.process_one(adapter=InterruptedTarget(recovery.settings.CONTROLLED_RECOVERY_ROOT),
                     incident_id=os.environ['FAILOVER_TEST_INCIDENT'])
"""


def _crash_after_write(incident_id, stage, target):
    db = connection.settings_dict
    result = subprocess.run(
        [sys.executable, "manage.py", "shell", "-c", CRASH_WORKER], cwd=ROOT,
        env={**os.environ, "DB_NAME": db["NAME"], "DB_HOST": db["HOST"], "DB_PORT": str(db["PORT"]),
             "DB_USER": db["USER"], "DB_PASSWORD": db["PASSWORD"],
             "CONTROLLED_RECOVERY_ROOT": str(target.root), "FAILOVER_TEST_STAGE": stage,
             "FAILOVER_TEST_INCIDENT": incident_id},
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 92, result.stderr
    lease = ControlledRecovery.objects.get(incident_id=incident_id).lease_until
    assert lease is not None
    time.sleep(max(0, (lease - timezone.now()).total_seconds()) + 0.05)


def _refs(repo):
    return _git(repo, "for-each-ref", "--format=%(refname)", "refs/cha-bagan/pull").decode().splitlines()


def test_restart_reconciles_committed_pr_and_merge_once(tmp_path, monkeypatch, provider_wire):
    target = LocalGitRecovery(tmp_path / "controlled")
    monkeypatch.setattr(settings, "CONTROLLED_RECOVERY_ROOT", target.root)
    sre = signed_in("crash-sre", "sre")
    platform = signed_in("crash-platform", "platform")
    incident_id = start(sre)["id"]
    url = f"/incidents/{incident_id}"

    call_command("run_worker", once=True)
    finding = sre.get(url).json()
    reviewed = command(sre, url + "/attribution", "h1", decision="confirm",
                       finding_revision=finding["finding_revision"], evidence_digest=finding["evidence_digest"])
    assert reviewed.status_code == 202, reviewed.json()
    call_command("run_worker", once=True)
    plan = platform.get(url).json()
    arguments = {"plan_revision": plan["finding_revision"], "plan_digest": plan["proposal_digest"],
                 "acknowledged_holds": [hold["guard"] for hold in plan["release_safety"]["clearable"]]}
    release = command(platform, url + "/actions", "release", **arguments)
    assert release.status_code == 202, release.json()
    accepted = release.json()
    effect_id = accepted["recovery"]["effect_id"]
    receipt = platform.get("/commands/release").json()
    assert receipt["effect_id"] == effect_id and receipt["event_seq"] == accepted["receipt"]["event_seq"]

    _crash_after_write(incident_id, "open", target)
    repository = target._repository(incident_id)
    head_ref, = _refs(repository)
    assert head_ref.endswith("/head")
    assert platform.get(url).json()["state"] == "PREPARING_PR"
    assert platform.get("/commands/release").json() == receipt
    assert recovery.process_one(adapter=target, incident_id=incident_id)
    opened = platform.get(url).json()
    assert opened["state"] == "AWAITING_H2"
    pr = opened["recovery"]["pr"]
    assert f"/{pr['pr_id']}/" in head_ref and _refs(repository) == [head_ref]

    h2 = command(platform, url + "/approvals", "h2", **h2_body(pr))
    assert h2.status_code == 202, h2.json()
    _crash_after_write(incident_id, "merge", target)
    assert platform.get(url).json()["state"] == "AWAITING_CI"
    assert _resolve(repository, MAIN) == pr["head_sha"]
    assert recovery.process_one(adapter=target, incident_id=incident_id)

    recovered = platform.get(url).json()
    assert recovered["state"] == "AWAITING_APPLY"
    assert recovered["recovery"]["effect_id"] == effect_id
    assert recovered["recovery"]["merge"] == {"revision": pr["head_sha"], "replayed": True}
    assert _refs(repository) == [head_ref, head_ref.removesuffix("head") + "merged"]
    assert [entry["type"] for entry in recovered["history"]].count("controlled_pr_opened") == 1
    assert [entry["type"] for entry in recovered["history"]].count("controlled_pr_merged") == 1
    replay = command(platform, url + "/actions", "release", **arguments).json()
    assert replay["receipt"]["replayed"] and replay["recovery"]["effect_id"] == effect_id
