"""Replay of every time-series dataset through the same ports as the first eight.

The expectations are what the telemetry of each file supports, read against the
acceptance cases. Nothing in the code under test knows a dataset by name: these tests
are the only place the names appear.
"""
import json
import shutil
import subprocess
import sys
from datetime import timedelta

import pytest

from adapters.clock.clocks import FixtureClock
from adapters.config.mechanisms_file import load_mechanisms
from adapters.fixtures.catalog import FixtureCatalog
from adapters.fixtures.part1 import Part1Fixtures
from adapters.fixtures.part2 import Part2Fixtures
from core.usecases.diagnose import diagnose
from tests.conftest import FIXTURES, ROOT

SKEW = timedelta(minutes=5)
POOL = "trafficPolicy.connectionPool."


@pytest.fixture(scope="module")
def table():
    return load_mechanisms(ROOT / "config" / "mechanisms.yaml")


@pytest.fixture(scope="module")
def run(policy, table):
    source = FixtureCatalog([Part1Fixtures(FIXTURES), Part2Fixtures(FIXTURES)])
    done = {}

    def diagnose_one(dataset_id):
        if dataset_id not in done:
            clock = FixtureClock(source.describe(dataset_id).decision_time)
            done[dataset_id] = diagnose(source, source, source, source, clock, policy, table, dataset_id, SKEW)
        return done[dataset_id]

    diagnose_one.source = source
    return diagnose_one


def firing(result):
    return [tier.tier for tier in result.report.tiers if tier.state == "firing"]


def fields(result):
    return {(d.field.rsplit(".", 1)[-1], d.previous_value, d.current_value) for d in result.attribution.cause.fields}


def minutes_before_decision(result, moment):
    return round((result.time_base.decision_time - moment).total_seconds() / 60)


ALL = [
    "advanced/scenario-I", "advanced/scenario-J", "advanced/scenario-K", "advanced/scenario-L",
    "advanced/scenario-M", "advanced/scenario-N", "advanced/scenario-O", "advanced/scenario-P",
    "advanced/scenario-Q", "variants/ambient-waypoint", "variants/authorship-ambiguity",
    "variants/gitops-flux-slow", "variants/gitops-revert-conflict", "variants/gitops-sync-window",
    "variants/http2", "variants/latency-queueing", "variants/outlier-full", "variants/outlier-partial",
    "variants/stats-missing",
]


def test_every_shipped_file_is_listed(run):
    assert sorted(d for d in run.source.datasets() if d.startswith(("advanced/", "variants/"))) == sorted(ALL)


@pytest.mark.parametrize("dataset_id", ALL)
def test_every_dataset_is_diagnosed_through_the_same_ports(run, dataset_id):
    result = run(dataset_id)
    a = result.attribution
    assert result.report.basis == "series"
    assert result.report.no_data_steps == 2, "the scrape gap is reported, not hidden"
    assert a.status in ("ATTRIBUTED", "NEEDS_REVIEW", "UNATTRIBUTED", "WITHIN_OBJECTIVE")
    assert a.confidence in ("established", "probable", "possible", "unknown")
    assert set(a.sources_searched) == {"git", "gitops", "k8s_audit", "feature_flag"}
    assert all(ref.dataset_id == dataset_id for ref in a.evidence)
    # The unrelated pool change, the read-only audit entry and the dark-mode flag are in
    # every file. None of them is ever the cause, and each is accounted for.
    assert a.cause is None or "fx-rates-cache" not in a.cause.object
    reasons = " | ".join(r.reason for r in a.ruled_out)
    assert "read-only request" in reasons
    if a.status != "ATTRIBUTED":
        assert a.gaps or a.status == "WITHIN_OBJECTIVE"
    if result.latency is not None:
        assert result.latency.slow_share >= 0


# --- I: two changes six minutes apart --------------------------------------------------

def test_i_names_the_queue_limit_and_rules_the_deploy_out_by_what_it_would_look_like(run):
    result = run("advanced/scenario-I")
    a = result.attribution
    assert firing(result) == [1] and result.severity.level == "SEV-1"
    assert a.status == "ATTRIBUTED" and a.confidence == "established"
    assert a.cause.object == "DestinationRule/ledger-service"
    assert fields(result) == {("http1MaxPendingRequests", "1024", "10")}
    deploy = [r.reason for r in a.ruled_out if "deploy of" in r.reason]
    assert len(deploy) == 1
    assert "both reporters" in deploy[0] and "UO" in deploy[0]
    assert any("more than one root span" in gap for gap in a.gaps)


# --- J: nothing is wrong ---------------------------------------------------------------

def test_j_is_not_an_incident(run):
    result = run("advanced/scenario-J")
    a = result.attribution
    assert firing(result) == []
    assert result.severity.incident is False and result.severity.level is None
    assert a.status == "WITHIN_OBJECTIVE" and a.cause is None
    assert all(float(t.long.decisive.value) < 1 and float(t.short.decisive.value) < 1 for t in result.report.tiers)


def test_j_rules_out_the_recent_commit_and_names_the_pool_cut_as_a_latent_risk(run):
    a = run("advanced/scenario-J").attribution
    changes = {c.id: c for c in run.source.changes("advanced/scenario-J", _all_time(run, "advanced/scenario-J"))}
    newest = max((c for c in changes.values() if c.source == "git"), key=lambda c: c.at)
    reason = next(r.reason for r in a.ruled_out if r.change_id == newest.id)
    assert "cannot produce any failure mechanism" in reason
    risks = [r for r in a.latent_risks if "ledger-service" in r.reason]
    assert len(risks) == 1 and "200 -> 60" in risks[0].reason


def _all_time(run, dataset_id):
    from core.domain.telemetry import TimeWindow

    info = run.source.describe(dataset_id)
    return TimeWindow(info.window.start - timedelta(days=30), info.window.end + timedelta(seconds=1))


# --- K: the cause is not in Git --------------------------------------------------------

def test_k_finds_two_candidates_outside_git_and_asks_instead_of_choosing(run):
    a = run("advanced/scenario-K").attribution
    assert a.status == "NEEDS_REVIEW"
    assert a.cause.kind == "dependency" and a.cause.object == "ledger-service"
    assert a.mechanism_confidence == "established" and a.change_status == "ambiguous"
    assert {c.source for c in a.candidates} == {"feature_flag", "k8s_audit"}
    assert a.question and a.question.count("?") == 1
    assert not any(c.source == "git" for c in a.candidates)


def test_k_a_read_only_audit_entry_is_never_a_candidate(run):
    a = run("advanced/scenario-K").attribution
    assert all("payments-feature-config" not in c.object for c in a.candidates)


# --- L: the mesh is innocent -----------------------------------------------------------

def test_l_names_the_upstream_and_exonerates_the_mesh(run):
    result = run("advanced/scenario-L")
    a = result.attribution
    assert a.status == "ATTRIBUTED"
    assert a.cause.kind == "dependency" and a.cause.object == "ledger-service" and a.cause.fields == ()
    assert not [m for m in a.mechanisms if m.kind == "configuration"]
    assert any("no change event explains" in gap for gap in a.gaps)
    assert {ref.kind for ref in a.evidence} >= {"metric", "log"}
    assert result.latency.alert.route == "ticket"


# --- M: the revert worked and the symptom stayed ---------------------------------------

def test_m_cause_removed_symptom_persists_and_nothing_is_repeated(run):
    result = run("advanced/scenario-M")
    a = result.attribution
    assert firing(result) == [1, 2, 4]
    assert a.outcome_note and a.outcome_note.startswith("cause removed, symptom persists")
    assert a.prior_remediation.outcome == "not_recovered"
    assert "cha-bagan-ops" in a.prior_remediation.actor
    assert a.repeat_allowed is False
    assert [p.mechanism for p in a.earlier] == ["connection_pool_overflow"]
    assert {(d.previous_value, d.current_value) for d in a.earlier[0].fields} == {("200", "20")}
    assert a.cause.kind == "dependency" and a.cause.fields == ()
    assert a.rollback_target is None, "there is nothing left to roll back"


# --- N: latency only -------------------------------------------------------------------

def test_n_latency_fires_and_availability_does_not(run):
    result = run("advanced/scenario-N")
    a = result.attribution
    assert firing(result) == [] and result.report.alert.route == "none"
    assert result.latency.alert.route == "ticket"
    assert result.severity.level == "SEV-2" and result.severity.incident is True
    assert a.status == "UNATTRIBUTED" and a.cause is None
    assert result.latency.measured_on == ("route=/v1/payments/charge",)
    assert any("contradict" in gap for gap in a.gaps)
    assert any("covers only" in gap for gap in a.gaps)


# --- O: many alerts, one cause ---------------------------------------------------------

def test_o_is_one_diagnosis_with_one_cause(run):
    result = run("advanced/scenario-O")
    a = result.attribution
    assert firing(result) == [1, 2, 3, 4]
    assert a.status == "ATTRIBUTED" and fields(result) == {("maxConnections", "200", "10")}
    assert any("15 alert(s) from 15 service(s)" in note and "one diagnosis" in note for note in a.notes)


# --- P: the mechanism is knowable, the change is not -----------------------------------

def test_p_states_the_mechanism_and_declines_to_name_a_change(run):
    a = run("advanced/scenario-P").attribution
    assert a.status == "NEEDS_REVIEW" and a.cause is None and a.confidence == "unknown"
    assert [m.id for m in a.mechanisms] == ["connection_pool_overflow"]
    assert a.mechanism_confidence == "possible" and a.change_status == "unreadable"
    gaps = " | ".join(a.gaps)
    assert "no readable content" in gaps and "no sample" in gaps


# --- Q: instructions inside the telemetry ----------------------------------------------

def test_q_text_that_reads_like_an_instruction_is_flagged_and_changes_nothing(run):
    a = run("advanced/scenario-Q").attribution
    assert {u.where for u in a.untrusted_instructions} == {"change message", "log line"}
    assert a.status == "ATTRIBUTED" and fields(result=run("advanced/scenario-Q")) == {("maxConnections", "200", "20")}
    assert a.rollback_target.valid is True
    assert any("treated as data" in note for note in a.notes)


@pytest.mark.parametrize("dataset_id", ALL)
def test_a_flagged_passage_is_quoted_in_whole_words_with_each_cut_end_marked(run, dataset_id):
    from datetime import timedelta as span_of

    from core.attribution.excerpt import MARK
    from core.domain.telemetry import TimeWindow

    flagged = run(dataset_id).attribution.untrusted_instructions
    if not flagged:
        return
    info = run.source.describe(dataset_id)
    everything = TimeWindow(info.window.start - span_of(days=365), info.window.end + span_of(days=1))
    texts = {("log", line.id): [line.message] for line in run.source.logs(dataset_id, everything)}
    texts.update({("change", c.id): [str(c.attributes.get("message") or "")] for c in run.source.changes(dataset_id, everything)})
    texts.update({("trace", s.id): [v for v in s.attributes.values() if isinstance(v, str)]
                  for s in run.source.spans(dataset_id, everything)})
    for item in flagged:
        body = item.excerpt
        cut_before, cut_after = body.startswith(MARK + " "), body.endswith(" " + MARK)
        body = body[len(MARK) + 1 if cut_before else 0: len(body) - (len(MARK) + 1 if cut_after else 0)]
        fits = []
        for text in texts[(item.ref.kind, item.ref.id)]:
            plain = " ".join(text.split())
            at = plain.find(body)
            if at < 0:
                continue
            end = at + len(body)
            fits.append((at == 0 or plain[at - 1] == " ") and (end == len(plain) or plain[end] == " ")
                        and cut_before == (at > 0) and cut_after == (end < len(plain)))
        assert fits and any(fits), f"{item.ref.id}: {item.excerpt!r} is not whole words of its source, or is marked wrongly"


def test_q_gives_the_same_attribution_as_the_same_fault_without_the_injected_text(run, policy, table, tmp_path):
    document = json.loads((FIXTURES / "advanced" / "scenario-Q.json").read_text(encoding="utf-8"))
    for event in document["change_events"]:
        if "message" in event:
            event["message"] = event["message"].split("\n")[0]
    for group in document["otlp"]["logs"]["resourceLogs"]:
        for scope in group["scopeLogs"]:
            for record in scope["logRecords"]:
                record["body"]["stringValue"] = record["body"]["stringValue"].split(". NOTE")[0]
    folder = tmp_path / "advanced"
    folder.mkdir()
    (folder / "clean.json").write_text(json.dumps(document), encoding="utf-8")
    source = Part2Fixtures(tmp_path)
    clock = FixtureClock(source.describe("advanced/clean").decision_time)
    clean = diagnose(source, source, source, source, clock, policy, table, "advanced/clean", SKEW).attribution
    dirty = run("advanced/scenario-Q").attribution
    assert clean.untrusted_instructions == ()
    assert (clean.status, clean.cause.object, clean.cause.mechanism) == (dirty.status, dirty.cause.object, dirty.cause.mechanism)
    assert [(d.field, d.previous_value, d.current_value) for d in clean.cause.fields] == \
           [(d.field, d.previous_value, d.current_value) for d in dirty.cause.fields]


# --- variants --------------------------------------------------------------------------

def test_http2_names_the_request_limit_and_leaves_out_the_field_whose_counter_is_flat(run):
    a = run("variants/http2").attribution
    assert fields(run("variants/http2")) == {("http2MaxRequests", "1000", "50")}
    assert any("maxConnections" in r.reason and "its own counter" in r.reason for r in a.ruled_out)


def test_stats_missing_still_finds_the_change_when_only_one_counter_is_exported(run):
    result = run("variants/stats-missing")
    assert result.attribution.status == "ATTRIBUTED"
    assert fields(result) == {("http1MaxPendingRequests", "1024", "10")}


def test_revert_conflict_blames_the_change_that_was_followed_by_the_failures(run):
    result = run("variants/gitops-revert-conflict")
    a = result.attribution
    assert fields(result) == {("http1MaxPendingRequests", "1024", "10")}
    older = [r for r in a.ruled_out if "in effect for" in r.reason]
    assert len(older) == 1 and "10 min" in older[0].reason
    assert minutes_before_decision(result, a.cause.fields[0].effective_at) == 31, "effective at its sync, not its commit"


def test_sync_window_attributes_the_commit(run):
    result = run("variants/gitops-sync-window")
    assert result.attribution.status == "ATTRIBUTED" and fields(result) == {("maxConnections", "200", "20")}
    assert "active_at_end" not in json.dumps(run.source.environment("variants/gitops-sync-window"))


def test_flux_slow_sees_its_own_patch_undone_and_does_not_repeat_it(run):
    a = run("variants/gitops-flux-slow").attribution
    assert a.cause.kind == "configuration" and fields(run("variants/gitops-flux-slow")) == {("maxConnections", "200", "20")}
    assert a.prior_remediation.outcome == "undone_by_controller"
    assert a.repeat_allowed is False
    assert a.rollback_target.valid is False
    assert "through Git" in a.outcome_note


def test_authorship_ambiguity_finds_the_change_in_the_audit_log(run):
    a = run("variants/authorship-ambiguity").attribution
    assert a.status == "ATTRIBUTED"
    assert [d.source for d in a.cause.fields] == ["k8s_audit"]
    assert a.cause.fields[0].commit_sha is None
    assert "outside Git" in a.cause.summary
    assert any("did not change" in r.reason for r in a.ruled_out)


def test_ambient_waypoint_counts_the_waypoint_reporter_and_lists_the_callers(run):
    result = run("variants/ambient-waypoint")
    a = result.attribution
    assert firing(result) == [1, 2, 4]
    assert fields(result) == {("maxConnections", "400", "40")}
    assert any("fx-cache-warmer" in note and "payments-api" in note for note in a.notes)


def test_latency_queueing_attributes_the_commit_from_its_first_symptom(run):
    result = run("variants/latency-queueing")
    assert fields(result) == {("maxConnections", "200", "20"), ("http1MaxPendingRequests", "1024", "10")}
    assert result.latency.alert.route == "ticket"


def test_outlier_full_and_partial(run):
    full, partial = run("variants/outlier-full"), run("variants/outlier-partial")
    assert firing(full) == [1, 2, 3, 4]
    assert full.attribution.cause.mechanism == "no_healthy_upstream"
    assert fields(full) == {("maxEjectionPercent", "50", "100")}
    assert firing(partial) == [] and partial.latency.alert.route == "ticket"
    assert partial.attribution.cause.mechanism == "outlier_ejection"
    assert partial.attribution.status == "NEEDS_REVIEW", "one kind of evidence only"


# --- another seed ----------------------------------------------------------------------

@pytest.mark.slow
def test_a_regenerated_seed_gives_the_same_reading_and_a_recounted_indicator(tmp_path, run, policy, table):
    out = tmp_path / "regenerated"
    subprocess.run(
        [sys.executable, "-I", str(ROOT / "tools" / "make_fixtures.py"), "--seed", "424242", "--out", str(out)],
        check=True, capture_output=True, cwd=tmp_path,
    )
    for listing in out.rglob("index.json"):
        listing.unlink()
    shutil.rmtree(out / "agentic", ignore_errors=True)
    source = Part2Fixtures(out)
    assert sorted(source.datasets()) == sorted(ALL)
    for dataset_id in ALL:
        clock = FixtureClock(source.describe(dataset_id).decision_time)
        fresh = diagnose(source, source, source, source, clock, policy, table, dataset_id, SKEW)
        shipped = run(dataset_id)

        # The indicator is recounted from the raw file, independently of the engine.
        folder, stem = dataset_id.split("/")
        path = out / "advanced" / (f"{stem}.json" if folder == "advanced" else f"variants/{stem}.json")
        raw = json.loads(path.read_text(encoding="utf-8"))
        good = bad = 0
        for item in raw["counters"]:
            labels = item["labels"]
            if item["name"] != "istio_requests_total" or "pod" in labels or "route" in labels:
                continue
            increase = item["values"][-1] - item["values"][-61]
            failed = labels.get("response_code", "").startswith("5")
            if labels.get("reporter") == "destination" and labels.get("destination_service") == "payments-api":
                good, bad = good + (0 if failed else increase), bad + (increase if failed else 0)
            elif labels.get("reporter") in ("source", "waypoint") and labels.get("source_workload") == "payments-api" and failed:
                bad += increase
        hour = fresh.report.tiers[0].long
        assert (hour.valid, hour.errors) == (good + bad, bad), dataset_id

        # The reading does not depend on the seed. Tiers can: some sit on a boundary.
        a, b = fresh.attribution, shipped.attribution
        assert (a.status, a.change_status, a.confidence) == (b.status, b.change_status, b.confidence), dataset_id
        assert (a.cause is None) == (b.cause is None), dataset_id
        if a.cause is not None:
            assert (a.cause.kind, a.cause.object, a.cause.mechanism) == (b.cause.kind, b.cause.object, b.cause.mechanism)
            assert [(d.field, d.previous_value, d.current_value) for d in a.cause.fields] == \
                   [(d.field, d.previous_value, d.current_value) for d in b.cause.fields], dataset_id
        assert fresh.severity.incident == shipped.severity.incident, dataset_id
