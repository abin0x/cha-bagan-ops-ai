"""Local authenticated contract adapter for the frontend acceptance tests."""

from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
from typing import Annotated, Literal
from urllib.parse import parse_qs

from fastapi import Cookie, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field


@asynccontextmanager
async def lifespan(_app):
    pid_file = os.environ.get("CHA_TEST_PID_FILE")
    if pid_file:
        Path(pid_file).write_text(str(os.getpid()), encoding="utf-8")
    yield


app = FastAPI(title="CHA-BAGAN test adapter", version="1.0.0", lifespan=lifespan)
SEED = Path(os.environ.get("CHA_TEST_SEED", ".test-adapter/seed.json"))
DATABASE = Path(os.environ.get("CHA_TEST_DATABASE", ".test-adapter/store.sqlite3"))
REPLICA = os.environ.get("CHA_TEST_REPLICA", "test-api")

ROLES = {
    "sre": ("Farzana Noor", "SRE", {"confirm-attribution", "correct-attribution", "edit-plan", "approve-revision", "reject-plan", "resume-planning", "close-incident", "open-revert", "merge-revert", "lower-autonomy", "stop-writes"}),
    "platform": ("Tahmid Islam", "Platform engineer", {"edit-plan", "approve-revision", "reject-plan", "open-revert", "merge-revert"}),
    "owner": ("Nayma Rahman", "Service owner", {"confirm-attribution", "correct-attribution"}),
    "viewer": ("Rafi Hasan", "Engineering manager", set()),
}

Action = Literal[
    "confirm-attribution", "correct-attribution", "edit-plan", "approve-revision",
    "reject-plan", "resume-planning", "close-incident", "open-revert", "merge-revert",
    "lower-autonomy", "stop-writes",
]


class SourceContext(BaseModel):
    mode: Literal["official corrected", "labelled legacy", "team-generated", "live"]
    profile: str
    description: str


class IncidentSummary(BaseModel):
    id: str
    caseId: str
    title: str
    journey: str
    scope: str
    owner: str
    severity: Literal["SEV-1", "SEV-2", "SEV-3", "Unrated"]
    lifecycle: Literal["DETECTED", "ATTRIBUTING", "ATTRIBUTED", "NEEDS_REVIEW", "PLANNING", "AWAITING_APPROVAL", "EXECUTING", "VERIFYING", "RESOLVED", "ESCALATED"]
    attribution: Literal["Unattributed", "AI proposed", "Operator confirmed", "Operator corrected"]
    observedAt: str
    failed: int | None
    total: int | None
    nextDecision: str
    held: bool
    source: SourceContext


class QueueProjection(BaseModel):
    incidents: list[IncidentSummary]
    source: SourceContext
    observedAt: str


class IncidentProjection(IncidentSummary):
    sequence: int
    environment: str
    clock: str
    permissions: dict
    csrfToken: str
    impact: dict
    findings: dict
    plan: dict
    verification: dict
    evidence: list[dict]
    events: list[dict]
    trajectory: list[dict]
    evaluation: list[dict]
    correctionReuse: str | None


class CommandInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    expectedSequence: int = Field(ge=0)
    expectedPlanRevision: int = Field(ge=0)
    scope: str
    arguments: dict[str, str]
    rationale: str = Field(min_length=1, max_length=2000)


class CommandReceipt(BaseModel):
    id: str
    state: Literal["acknowledged", "applied", "refused"]
    sequence: int
    effectId: str | None
    duplicate: bool
    message: str


class DemoRole(BaseModel):
    role: Literal["sre", "platform", "owner", "viewer"]


@contextmanager
def database():
    connection = sqlite3.connect(DATABASE, timeout=7, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
    finally:
        connection.close()


def initialize():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    with database() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, projection TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, role TEXT NOT NULL, csrf TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS commands (
                incident TEXT NOT NULL, actor TEXT NOT NULL, key TEXT NOT NULL,
                input TEXT NOT NULL, receipt TEXT NOT NULL, PRIMARY KEY (incident, actor, key)
            );
            CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)
        db.execute("BEGIN IMMEDIATE")
        db.executemany("INSERT OR IGNORE INTO incidents VALUES (?, ?)", [
            (key, json.dumps(value)) for key, value in seed["incidents"].items()
        ])
        db.execute("INSERT OR IGNORE INTO settings VALUES ('queue', ?)", (json.dumps(seed["queue"]),))
        db.commit()


@app.middleware("http")
async def private_responses(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Test-Replica"] = REPLICA
    return response


@app.get("/readyz")
def ready():
    with database() as db:
        db.execute("SELECT 1 FROM incidents LIMIT 1").fetchone()
    return {"ready": True, "mode": "team-generated test adapter", "replica": REPLICA}


@app.post("/demo/session", status_code=201)
def demo_session(role: DemoRole, response: Response):
    session_id, csrf = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    with database() as db:
        db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (session_id, role.role, csrf))
    response.set_cookie("chabagan_session", session_id, path="/", httponly=True, samesite="lax")
    return {"role": role.role, "adapter": "team-generated test adapter"}


@app.post("/demo/session/browser", include_in_schema=False)
async def demo_browser_session(request: Request):
    if request.headers.get("sec-fetch-site") != "same-origin":
        raise HTTPException(403, "Open the role selector from the local console.")
    form = parse_qs((await request.body()).decode("utf-8"))
    role = form.get("role", [None])[0]
    if role not in ROLES:
        raise HTTPException(422, "Choose a seeded operator role.")
    response = RedirectResponse("/incidents", status_code=303)
    demo_session(DemoRole(role=role), response)
    return response


SessionCookie = Annotated[str | None, Cookie(alias="chabagan_session")]


def operator(db, cookie):
    row = db.execute("SELECT role, csrf FROM sessions WHERE id = ?", (cookie,)).fetchone()
    if not row:
        raise HTTPException(401, "An operator session is required.")
    return row["role"], row["csrf"]


def incident(db, incident_id):
    row = db.execute("SELECT projection FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Incident not found.")
    return json.loads(row["projection"])


def may_read(role, data):
    return role != "owner" or data["caseId"] in {"A", "B", "K", "N"}


def capabilities(db, role, data):
    actor, label, allowed = ROLES[role]
    plan = data["plan"]
    lifecycle = data["lifecycle"]
    global_stop = db.execute("SELECT 1 FROM settings WHERE name = 'stop-writes'").fetchone() is not None
    finding_open = data["findings"]["decision"] is None
    observed = data["verification"]
    held_guards = {guard["name"] for guard in plan["guards"] if guard["status"] == "Held"}
    guarded = bool(held_guards - {"Approval"})
    approval_guarded = bool(held_guards - {"Approval", "Human recency"})
    revert_requested = any(step["title"] == "Open scoped revert PR" for step in plan["steps"])
    editable = lifecycle in {"ATTRIBUTED", "PLANNING", "AWAITING_APPROVAL"} or (plan["state"] == "Approved" and not revert_requested and lifecycle == "EXECUTING")
    labels = {
        "confirm-attribution": ("Confirm attribution", finding_open, "A finding is already recorded."),
        "correct-attribution": ("Correct attribution", lifecycle != "RESOLVED", "The incident is closed."),
        "edit-plan": ("Edit plan", editable, "Confirm attribution or resume planning first."),
        "approve-revision": ("Approve this revision", lifecycle in {"PLANNING", "AWAITING_APPROVAL"} and not approval_guarded and plan["approval"]["state"] in {"Required", "Invalidated"}, "The current plan needs to clear its guards and be reviewed."),
        "reject-plan": ("Reject with reason", lifecycle in {"PLANNING", "AWAITING_APPROVAL"}, "There is no active plan to reject."),
        "resume-planning": ("Resume planning", lifecycle in {"ESCALATED", "NEEDS_REVIEW"}, "The incident has no suspended planning step."),
        "close-incident": ("Close verified incident", lifecycle == "VERIFYING" and observed["closureEligible"], observed["closureReason"]),
        "open-revert": ("Open scoped revert PR", plan["state"] == "Approved" and not guarded and not plan["mergedRevision"] and not revert_requested, "A fresh exact approval and an unqueued revert are required."),
        "merge-revert": ("Merge reviewed diff", any(step["title"] == "CI checks" and step["status"] == "Passed" for step in plan["steps"]) and not plan["mergedRevision"] and plan["state"] == "Approved" and not guarded, "An approved open PR with passing CI is required."),
        "lower-autonomy": ("Lower autonomy", plan["autonomy"] != "L0", "This plan is already at L0."),
        "stop-writes": ("Stop all agent writes", not global_stop, "The adapter is already at global L0."),
    }
    output = []
    for action, (action_label, permitted, reason) in labels.items():
        if action not in allowed:
            permitted, reason = False, "This session cannot perform the action in this scope."
        elif global_stop and action in {"open-revert", "merge-revert", "approve-revision"}:
            permitted, reason = False, "Agent writes are stopped globally at L0."
        output.append({"action": action, "label": action_label, "allowed": permitted, "reason": "" if permitted else reason})
    if global_stop:
        plan["autonomy"] = "L0"
    return {"actor": actor, "role": label, "scope": data["scope"], "capabilities": output}


@app.get("/incidents", response_model=QueueProjection, operation_id="listIncidents")
def list_incidents(chabagan_session: SessionCookie = None):
    with database() as db:
        role, _ = operator(db, chabagan_session)
        queue = json.loads(db.execute("SELECT value FROM settings WHERE name = 'queue'").fetchone()["value"])
        ids = [row["id"] for row in queue["incidents"]]
        queue["incidents"] = [record for id in ids if may_read(role, record := incident(db, id))]
        return queue


@app.get("/incidents/{incident_id}", response_model=IncidentProjection, operation_id="getIncident")
def get_incident(incident_id: str, chabagan_session: SessionCookie = None):
    with database() as db:
        role, csrf = operator(db, chabagan_session)
        data = incident(db, incident_id)
        if not may_read(role, data):
            raise HTTPException(403, "This incident is outside the session's scope.")
        data["permissions"] = capabilities(db, role, data)
        data["csrfToken"] = csrf
        return data


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def record_decision(db, data, submitted, actor, at):
    plan, findings, verification = data["plan"], data["findings"], data["verification"]
    action = submitted.action
    label, kind = "", "Decision"
    if action in {"confirm-attribution", "correct-attribution"}:
        confirmed = action == "confirm-attribution"
        title = findings["leading"]["title"] if confirmed else (submitted.arguments.get("finding") or submitted.arguments.get("title"))
        if not title:
            raise HTTPException(422, "A corrected finding is required.")
        cause_kind = findings["leading"]["kind"] if confirmed else submitted.arguments.get("kind")
        if cause_kind not in {"Configuration", "Workload", "Dependency", "Evidence gap"}:
            raise HTTPException(422, "Choose the type of finding supported by the evidence.")
        label = "Attribution confirmed" if confirmed else "Attribution corrected"
        findings["decision"] = {"kind": "Confirmed" if confirmed else "Corrected", "actor": actor, "at": at, "rationale": submitted.rationale, "title": title, "causeKind": cause_kind}
        data.update(attribution="Operator confirmed" if confirmed else "Operator corrected", lifecycle="ATTRIBUTED", nextDecision="Review scoped plan")
    elif action == "edit-plan":
        edits = {key.removeprefix("field:"): value for key, value in submitted.arguments.items() if key.startswith("field:")}
        valid_paths = {field["path"] for field in plan["fields"]}
        if not edits or edits.keys() - valid_paths:
            raise HTTPException(422, "Supply changes to fields in the reviewed plan.")
        if all(field["after"] == edits.get(field["path"], field["after"]) for field in plan["fields"]):
            raise HTTPException(422, "Change at least one reviewed field value.")
        for field in plan["fields"]:
            if field["path"] in edits:
                field["after"] = edits[field["path"]]
        if "to" in plan["arguments"] and len(plan["fields"]) == 1:
            plan["arguments"]["to"] = plan["fields"][0]["after"]
        plan["revision"] += 1
        plan["digest"] = hashlib.sha256(json.dumps(plan["fields"], sort_keys=True).encode()).hexdigest()
        plan["state"] = "Held" if data["held"] else "Proposed"
        plan["approval"] = {"state": "Invalidated", "expiresAt": None, "actor": None}
        for guard in plan["guards"]:
            if guard["name"] == "Approval":
                guard.update(status="Held", reason="The plan changed after review.", unblock="An authorized operator can approve the new exact revision.")
        data.update(lifecycle="AWAITING_APPROVAL", nextDecision="Review the edited revision")
        label = "Plan revision edited"
    elif action in {"approve-revision", "open-revert", "merge-revert"}:
        expected = {**plan["arguments"], "planDigest": plan["digest"]}
        if submitted.arguments != expected:
            raise HTTPException(409, "The exact action arguments changed. Review the current plan.")
        expires = plan["approval"]["expiresAt"]
        if plan["approval"]["state"] == "Expired" or (expires and datetime.fromisoformat(expires) < datetime.fromisoformat(at)):
            raise HTTPException(410, "The reviewed approval has expired.")
        if action == "approve-revision":
            plan["state"] = "Approved"
            plan["approval"] = {"state": "Approved", "expiresAt": None, "actor": actor}
            for guard in plan["guards"]:
                if guard["name"] in {"Approval", "Human recency"} and guard["status"] == "Held":
                    guard.update(status="Pass", reason=f"{actor} approved the exact revision through human review.", unblock="None recorded.")
            data.update(lifecycle="EXECUTING", held=False, nextDecision="Open scoped revert PR")
            label = "Exact revision approved"
        else:
            title = "Open scoped revert PR" if action == "open-revert" else "Merge reviewed diff"
            if any(step["title"] == title and step["status"] == "Pending" for step in plan["steps"]):
                raise HTTPException(409, "This worker request is already pending.")
            plan["steps"].append({"title": title, "status": "Pending", "detail": "Queued for a worker observation.", "at": at})
            label = f"{title} requested"
    elif action == "reject-plan":
        plan["state"] = "Rejected"
        plan["approval"] = {"state": "Invalidated", "expiresAt": None, "actor": None}
        data.update(lifecycle="NEEDS_REVIEW", nextDecision="Resume planning")
        label = "Plan rejected"
    elif action == "resume-planning":
        data.update(lifecycle="PLANNING", nextDecision="Review scoped plan")
        plan["state"] = "Proposed"
        label = "Planning resumed"
    elif action == "close-incident":
        verification.update(closedBy=actor, closedAt=at)
        data.update(lifecycle="RESOLVED", nextDecision="Closure recorded")
        label, kind = "Verified incident closed", "Closure"
    elif action == "lower-autonomy":
        requested = submitted.arguments.get("level")
        levels = ["L0", "L1", "L2", "L3"]
        if requested not in levels[:levels.index(plan["autonomy"])]:
            raise HTTPException(422, "Choose an autonomy level below the current value.")
        plan["autonomy"] = requested
        label = f"Autonomy lowered to {plan['autonomy']}"
    elif action == "stop-writes":
        db.execute("INSERT INTO settings VALUES ('stop-writes', 'L0')")
        plan["autonomy"] = "L0"
        label = "Agent writes stopped globally"
    plan["nextDecision"] = data["nextDecision"]
    return label, kind


@app.post("/incidents/{incident_id}/commands", response_model=CommandReceipt, operation_id="submitIncidentCommand")
def submit_command(
    incident_id: str,
    submitted: CommandInput,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=150)],
    sent_csrf: Annotated[str, Header(alias="X-CSRF-Token")],
    chabagan_session: SessionCookie = None,
):
    with database() as db:
        role, csrf = operator(db, chabagan_session)
        if not secrets.compare_digest(csrf, sent_csrf):
            raise HTTPException(403, "The CSRF token does not match this session.")
        actor, _, permitted = ROLES[role]
        db.execute("BEGIN IMMEDIATE")
        data = incident(db, incident_id)
        if not may_read(role, data) or submitted.action not in permitted or submitted.scope != data["scope"]:
            raise HTTPException(403, "This session cannot perform the action in this scope.")
        existing = db.execute("SELECT input, receipt FROM commands WHERE incident = ? AND actor = ? AND key = ?", (incident_id, actor, key)).fetchone()
        raw = submitted.model_dump()
        if existing:
            if json.loads(existing["input"]) != raw:
                raise HTTPException(409, "This idempotency key already belongs to another intent.")
            return {**json.loads(existing["receipt"]), "duplicate": True}
        if submitted.expectedSequence != data["sequence"] or submitted.expectedPlanRevision != data["plan"]["revision"]:
            raise HTTPException(409, "The incident or plan revision changed. Review the refreshed projection.")
        if submitted.action == "approve-revision" and data["plan"]["approval"]["state"] == "Expired":
            raise HTTPException(410, "The reviewed approval has expired.")
        capability = next(entry for entry in capabilities(db, role, data)["capabilities"] if entry["action"] == submitted.action)
        if not capability["allowed"]:
            raise HTTPException(403, capability["reason"])
        at = timestamp()
        title, kind = record_decision(db, data, submitted, actor, at)
        data["sequence"] += 1
        command_id = f"cmd-{secrets.token_hex(8)}"
        data["events"].append({
            "id": command_id, "sequence": data["sequence"], "at": at, "actor": actor,
            "title": title, "rationale": submitted.rationale, "kind": kind, "revision": data["plan"]["revision"],
            "guard": None, "effectId": None, "evidenceIds": [],
        })
        receipt = {"id": command_id, "state": "acknowledged", "sequence": data["sequence"], "effectId": None, "duplicate": False, "message": title}
        db.execute("UPDATE incidents SET projection = ? WHERE id = ?", (json.dumps(data), incident_id))
        db.execute("INSERT INTO commands VALUES (?, ?, ?, ?, ?)", (incident_id, actor, key, json.dumps(raw), json.dumps(receipt)))
        db.commit()
        return receipt


@app.get("/incidents/{incident_id}/commands/{key}", response_model=CommandReceipt, operation_id="getIncidentCommand")
def get_command(incident_id: str, key: str, chabagan_session: SessionCookie = None):
    with database() as db:
        role, _ = operator(db, chabagan_session)
        data = incident(db, incident_id)
        if not may_read(role, data):
            raise HTTPException(403, "This incident is outside the session's scope.")
        row = db.execute("SELECT receipt FROM commands WHERE incident = ? AND actor = ? AND key = ?", (incident_id, ROLES[role][0], key)).fetchone()
        if not row:
            raise HTTPException(404, "No command with this key has been observed for this operator.")
        return json.loads(row["receipt"])


@app.post("/replays/{run_id}/commands", include_in_schema=False)
def reject_historical_command(run_id: str):
    return JSONResponse({"detail": "Historical runs are read-only."}, status_code=403)


@app.get("/health", include_in_schema=False)
@app.get("/platform-health", include_in_schema=False)
def platform_health(chabagan_session: SessionCookie = None):
    with database() as db:
        operator(db, chabagan_session)
        commands = db.execute("SELECT COUNT(*) FROM commands").fetchone()[0]
    at = timestamp()
    return {
        "source": "Local FastAPI acceptance adapter", "sequence": commands, "observedAt": at,
        "stale": False, "commander": "Ready", "worker": "Unknown", "queueDepth": None,
        "oldestQueuedSeconds": None, "telemetryAgeSeconds": None, "heartbeatAt": None,
        "lastObservationAt": None, "adapterMode": "Team-generated test adapter", "lastSyncAt": None,
        "checks": [{
            "id": "fastapi", "dependency": "FastAPI readiness", "group": "Commander", "status": "Ready",
            "observedAt": at, "lastSuccessAt": at,
            "detail": f"{REPLICA} queried the shared acceptance store. Worker and telemetry services were not supplied.",
            "evidence": {"id": "readiness", "type": "Readiness", "service": "FastAPI", "reporter": REPLICA, "query": "GET /readyz", "result": "Shared store query succeeded.", "gaps": "Worker observations unavailable.", "from": at, "until": at},
        }],
        "alerts": [],
    }


@app.get("/replays", include_in_schema=False)
def missing_projection(chabagan_session: SessionCookie = None):
    with database() as db:
        operator(db, chabagan_session)
    raise HTTPException(501, "This projection is unavailable on the local acceptance adapter.")


if __name__ == "__main__":
    initialize()
