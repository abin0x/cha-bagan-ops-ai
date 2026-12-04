"""Render the architecture field guide and its standalone operator workflow.

Run from any directory with Python, reportlab and pypdfium2 installed.
"""

from math import atan2, cos, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory

import pypdfium2 as pdfium
import reportlab
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


OUTPUT = Path(__file__).resolve().parent
W, H = 1060, 748
M, EDGE = 42, W - 42
PAPER, WHITE = "#F6F7F2", "#FFFFFF"
INK, TEXT, MUTED, RULE = "#172E2C", "#263E3C", "#516762", "#C7D3CB"
GREEN, LIGHT_GREEN = "#10664D", "#E7F3EA"
VIOLET, LIGHT_VIOLET = "#554483", "#EFEBF8"
AMBER, LIGHT_AMBER = "#875016", "#FBF0D9"
SLATE, LIGHT_SLATE = "#38525F", "#E9EFF0"
SERIF, SANS, BOLD = "Times-Bold", "GuideSans", "GuideSansBold"


def color(value):
    return HexColor(value)


def rect(c, x, y, w, h, fill, stroke=None, radius=0):
    c.setFillColor(color(fill))
    c.setLineWidth(0.9)
    c.setStrokeColor(color(stroke or fill))
    c.roundRect(x, H - y - h, w, h, radius, stroke=int(stroke is not None), fill=1)


def line(c, x1, y1, x2, y2, ink=RULE, width=1):
    c.setStrokeColor(color(ink))
    c.setLineWidth(width)
    c.line(x1, H - y1, x2, H - y2)


def write(c, x, y, value, size=12, font=SANS, ink=TEXT):
    c.setFillColor(color(ink))
    c.setFont(font, size)
    c.drawString(x, H - y, value)


def right(c, x, y, value, size=11, font=SANS, ink=MUTED):
    write(c, x - pdfmetrics.stringWidth(value, font, size), y, value, size, font, ink)


def paragraph(c, x, y, width, value, *, size=14, leading=20, ink=TEXT, max_lines=None):
    """Place wrapped copy, rejecting overflow instead of silently truncating it."""
    rows = []
    for block in value.split("\n"):
        words = block.split()
        row = ""
        for word in words:
            attempt = (row + " " + word).strip()
            if row and pdfmetrics.stringWidth(attempt, SANS, size) > width:
                rows.append(row)
                row = word
            else:
                row = attempt
        rows.append(row)
    if max_lines is not None and len(rows) > max_lines:
        raise ValueError(f"{len(rows)} lines exceed {max_lines}: {value}")
    for index, row in enumerate(rows):
        write(c, x, y + index * leading, row, size, ink=ink)
    return y + (len(rows) - 1) * leading


def arrow(c, points, ink=GREEN, width=1.65, head=6):
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        line(c, x1, y1, x2, y2, ink, width)
    (x1, y1), (x2, y2) = points[-2:]
    angle = atan2(y2 - y1, x2 - x1)
    shape = c.beginPath()
    shape.moveTo(x2, H - y2)
    for side in (-1, 1):
        direction = angle + pi + side * 0.52
        shape.lineTo(x2 + head * cos(direction), H - y2 - head * sin(direction))
    shape.close()
    c.setFillColor(color(ink))
    c.drawPath(shape, stroke=0, fill=1)


def header(c, context, title, subtitle):
    rect(c, 0, 0, W, H, PAPER)
    line(c, M, 38, EDGE, 38, RULE)
    write(c, M, 28, "CHA-BAGAN OPS AI", 11, BOLD, GREEN)
    right(c, EDGE, 28, context.upper(), 10, BOLD, MUTED)
    write(c, M, 84, title, 38, SERIF, INK)
    paragraph(c, M, 112, EDGE - M, subtitle, size=14, leading=19, max_lines=1)


def footer(c, page, reference):
    line(c, M, 707, EDGE, 707)
    write(c, M, 730, reference, 10, ink=MUTED)
    right(c, EDGE, 730, f"ARCHITECTURE FIELD GUIDE     {page} / 8", 9, BOLD, GREEN)
    c.showPage()


def panel(c, x, y, w, h, category, title, body, accent=GREEN, fill=WHITE):
    rect(c, x, y, w, h, fill, RULE, 8)
    write(c, x + 15, y + 23, category.upper(), 9.5, BOLD, accent)
    write(c, x + 15, y + 51, title, 19, BOLD, INK)
    paragraph(c, x + 15, y + 76, w - 30, body, size=13, leading=18,
              max_lines=int((h - 82) / 18) + 1)


def section(c, x, y, value):
    write(c, x, y, value.upper(), 11, BOLD, GREEN)


def details(c, x, y, w, title, body, *, max_lines=3):
    write(c, x, y, title, 17, BOLD, INK)
    return paragraph(c, x, y + 23, w, body, size=13, leading=18, max_lines=max_lines)


def page_context(c):
    header(c, "01  /  System context", "Who owns a payment incident?",
           "Implementation plan for cha-bagan-ops-ai. Django owns incident state. Two worker roles use the hosted OpenAI API.")
    panel(c, 42, 152, 255, 127, "Source", "Payment estate",
          "Workload signals, replay fixtures and four change feeds.", SLATE, LIGHT_SLATE)
    panel(c, 42, 311, 255, 127, "People", "Operator team",
          "SRE, service owner and platform engineer. Managers read impact and budget history.", AMBER, LIGHT_AMBER)
    panel(c, 352, 152, 341, 286, "Project boundary", "CHA-BAGAN OPS AI",
          "Today, Django calculates SLOs and Next.js displays incidents. The development API simulates incident decisions.\n\nBuild the Investigator, Recovery Planner and command service in the existing Python backend.")
    for ya in (215, 374):
        arrow(c, [(297, ya), (349, ya)])
    panel(c, 751, 148, 267, 94, "Hosted reasoning  /  planned", "OpenAI Responses API",
          "Serves both reasoning roles.", VIOLET, LIGHT_VIOLET)
    panel(c, 751, 256, 267, 108, "Effect provider", "Git, CI & controller",
          "Returns the checked diff, merge and applied revision.", SLATE, LIGHT_SLATE)
    panel(c, 751, 378, 267, 94, "Notification", "Page or ticket sink",
          "Deduplicates delivery.", SLATE, LIGHT_SLATE)
    for ya in (195, 310, 425):
        arrow(c, [(693, ya), (747, ya)])
    section(c, M, 503, "Named human decisions")
    for i, (num, label, body) in enumerate([
        ("H1", "Review the finding", "A scoped SRE or service owner signs a confirmation or correction before planning."),
        ("H2", "Approve the change", "A named platform engineer with scoped merge authority approves the exact PR head, base and diff."),
        ("H3", "Close the incident", "The on-call SRE records closure after the SLO engine verifies the recovery hold."),
    ]):
        x = M + i * 331
        line(c, x, 520, x + 310, 520, AMBER, 1.5)
        write(c, x, 553, num, 19, BOLD, AMBER)
        write(c, x + 43, 553, label, 17, BOLD, INK)
        paragraph(c, x, 581, 304, body, size=14, leading=21, max_lines=4)
    footer(c, 1, "Target checkout 732e97f  /  Architecture plan  /  4 December 2026")


def page_containers(c):
    header(c, "02  /  Deployment", "Where the two agents run",
           "Keep the two Django replicas and one restartable worker. Add a console ingress route and an outbound model adapter.")
    xs, ws = [42, 304, 566, 828], [198, 198, 198, 190]
    for x, w, title, desc in zip(xs, ws,
            ["Browser", "HAProxy", "Django / DRF × 2", "PostgreSQL"],
            ["Named operator session", "Host port 8080", "Host ports 8001 / 8002", "Events and heartbeats today"]):
        rect(c, x, 148, w, 76, LIGHT_SLATE, RULE, 8)
        write(c, x + 13, 180, title, 18, BOLD, INK)
        write(c, x + 13, 205, desc, 12, ink=TEXT)
    for x in [240, 502, 764]:
        arrow(c, [(x, 187), (x + 60, 187)])
    arrow(c, [(402, 224), (402, 252)])
    rect(c, 304, 255, 198, 69, WHITE, RULE, 7)
    write(c, 317, 281, "Next.js console", 16, BOLD, INK)
    write(c, 317, 304, "Port 3000 / planned route", 12)
    right(c, 1018, 251, "Add durable task leases, receipts and effect intents", 12, ink=MUTED)
    arrow(c, [(952, 258), (952, 335)])
    rect(c, 42, 339, 976, 159, WHITE, RULE, 8)
    section(c, 58, 365, "Planned duties for the existing Django worker")
    for x, w, title, body, tint, accent in [
            (58, 274, "Investigator", "Read-only evidence tools. Produces a cited, reviewable finding.", LIGHT_GREEN, GREEN),
            (350, 274, "Recovery Planner", "Consumes the reviewed finding. Produces a versioned proposal.", LIGHT_VIOLET, VIOLET),
            (642, 360, "Policy, dispatch & verification", "Checks authority and revision, reconciles effects and evaluates recovery on schedule.", LIGHT_SLATE, SLATE)]:
        rect(c, x, 380, w, 101, tint, None, 5)
        write(c, x + 12, 407, title, 16, BOLD, accent)
        paragraph(c, x + 12, 432, w - 24, body, size=13, leading=18, max_lines=3)
    section(c, 42, 535, "Integration boundaries")
    details(c, 42, 567, 297, "Evidence sources",
            "The fixture reader serves original and corrected A–H today. Add run-specific cutoffs first, then live signal adapters and advanced replays.", max_lines=5)
    details(c, 377, 567, 295, "Worker-only API key",
            "Split the shared Compose environment. Inject OPENAI_API_KEY into the worker only. Projected state reaches Next.js through Django.", max_lines=5)
    details(c, 711, 567, 307, "Operations under load",
            "The worker currently sends heartbeats. Give verification, expiry and reconciliation independent capacity when hosted reasoning is slow.", max_lines=5)
    footer(c, 2, "Today HAProxy routes to Django only. Both replica containers listen on port 8000.")


def stage(c, x, y, step, title, owner, body, accent, tint):
    rect(c, x, y, 292, 112, WHITE, RULE, 8)
    rect(c, x + 2, y + 8, 4, 96, accent, None, 2)
    rect(c, x + 16, y + 13, 30, 20, tint, None, 3)
    write(c, x + 22, y + 27, step, 10, BOLD, accent)
    write(c, x + 55, y + 27, owner.upper(), 9.5, BOLD, accent)
    example_priority = {"02": "P2", "03": "P1", "04": "P1"}.get(step)
    if example_priority:
        rect(c, x + 247, y + 12, 30, 21, tint, None, 8)
        write(c, x + 254, y + 27, example_priority, 10, BOLD, accent)
    write(c, x + 16, y + 59, title, 21, BOLD, INK)
    paragraph(c, x + 16, y + 82, 261, body, size=12.1, leading=17, max_lines=2)


def page_workflow(c):
    header(c, "03  /  Incident workflow", "From payment signal to verified closure",
           "Planned operator workflow. The Investigator and Recovery Planner share the OpenAI Responses API and one incident budget.")
    a, b, d = 42, 384, 726
    top, middle, bottom = 139, 288, 437
    for x, y, n, title, owner, body, accent, tint in [
        (a, top, "00", "Monitoring", "Telemetry pipeline", "Collect edge outcomes, traces, logs and change events.", SLATE, LIGHT_SLATE),
        (b, top, "01", "Impact", "SLO engine", "Count eligible failed payments and exclusions. Evaluate burn and coverage.", SLATE, LIGHT_SLATE),
        (d, top, "02", "Triage", "Investigator", "Scope the affected cohort and propose an accountable service owner.", GREEN, LIGHT_GREEN),
        (d, middle, "03", "Evidence", "Investigator", "Cite the suspected mechanism, contrary evidence and any missing fact.", GREEN, LIGHT_GREEN),
        (b, middle, "04", "Plan", "Recovery Planner", "Use the reviewed finding to propose an exact change and recovery check.", VIOLET, LIGHT_VIOLET),
        (a, middle, "05", "Approval", "H2  /  Platform engineer", "Approve the PR base, head and diff. An edit or rebase needs fresh approval.", AMBER, LIGHT_AMBER),
        (a, bottom, "06", "Apply", "Policy + worker", "Check CI and authority, merge, then observe the controller’s applied revision.", SLATE, LIGHT_SLATE),
        (b, bottom, "07", "Verify", "SLO engine", "Check the original symptom for the entire covered post-apply hold.", SLATE, LIGHT_SLATE),
        (d, bottom, "08", "Close", "H3  /  On-call SRE", "Record closure against verified recovery. Queue lessons at P3.", AMBER, LIGHT_AMBER),
    ]:
        stage(c, x, y, n, title, owner, body, accent, tint)
    for y in (top + 56, bottom + 56):
        for x in (a, b):
            arrow(c, [(x + 292, y), (x + 338, y)], SLATE)
    for x, y in [(d + 146, top), (a + 146, middle)]:
        arrow(c, [(x, y + 112), (x, y + 145)], SLATE)
    arrow(c, [(b, middle + 56), (a + 296, middle + 56)], SLATE)
    arrow(c, [(d, middle + 56), (b + 296, middle + 56)], AMBER, 2)
    write(c, 692, middle + 46, "H1", 11, BOLD, AMBER)
    rect(c, a, 570, 480, 120, LIGHT_AMBER, None, 7)
    write(c, a + 16, 594, "H1  /  REVIEWED HANDOFF", 11, BOLD, AMBER)
    paragraph(c, a + 16, 618, 449,
            "An on-call SRE or scoped service owner signs the finding. Missing proof returns to the Investigator. If recovery fails, recheck the cause or ask the Planner for a different change.",
              size=13, leading=18, max_lines=4)
    rect(c, 538, 570, 480, 120, LIGHT_GREEN, None, 7)
    write(c, 554, 594, "EXAMPLE PRIORITIES  /  ONE INCIDENT", 11, BOLD, GREEN)
    paragraph(c, 554, 618, 449,
              "Triage begins at P2. Confirmed urgent impact raises evidence work to P1. After H1, planning receives P1 if the urgency persists. Human review waits outside the model queue.",
              size=13, leading=18, max_lines=4)
    footer(c, 3, "Approval, revocation, dispatch reconciliation and scheduled verification run independently of model priority.")


def page_evidence(c):
    header(c, "04  /  Evidence and handoff", "What the Investigator hands to the Planner",
           "The corrected A fixture supplies a worked diagnosis. A named review binds the finding to the evidence visible at the time.")
    for x, value, unit in [(42, "4,260 / 30,000", "failed eligible payments"),
                           (373, "142×", "five-minute burn at the 99.9% SLO"),
                           (704, "a41f9c2", "effective revision at 01:56")]:
        rect(c, x, 146, 314, 87, LIGHT_GREEN, None, 7)
        write(c, x + 15, 186, value, 27, BOLD, GREEN)
        write(c, x + 15, 212, unit, 12, ink=TEXT)
    section(c, M, 271, "Investigator  /  Reproduce the finding")
    rows = [
        ("01", "Count outcomes", "MET-A1 and MET-A2 reconcile with the edge rows. The shipped profile pages on 5 of 60 minutes. Add a covered-window profile for paging."),
        ("02", "Locate the failure", "MET-A7 counts caller-side UO/503. LOG-A1 joins SPN-A3 on trace tr-a01 at payments-api. The missing ledger SERVER span has uncertain coverage."),
        ("03", "Inspect the diff", "CFG-014 and CFG-014b change ledger maxConnections from 200 to 20 and http1MaxPendingRequests from 1,024 to 10."),
        ("04", "Fix replay cutoffs", "A query ending at 02:01 returned the 02:05 metric. Pre-sync queries exposed the later applied revision. Gate observations by their availability."),
    ]
    for i, (n, title, body) in enumerate(rows):
        y = 291 + 72 * i
        line(c, M, y, 600, y)
        write(c, M, y + 25, n, 12, BOLD, GREEN)
        write(c, M + 37, y + 25, title, 14, BOLD, INK)
        paragraph(c, M + 185, y + 23, 373, body, size=12.2, leading=16, max_lines=3)
    rect(c, 628, 254, 390, 347, WHITE, RULE, 8)
    section(c, 645, 280, "Versioned handoff")
    details(c, 645, 315, 351, "1. Submit a candidate",
            "Record the scoped owner, mechanism, supporting and contrary references, gaps and evidence watermark.")
    details(c, 645, 410, 351, "2. Sign the finding  /  H1",
            "The SRE or service owner confirms or corrects the version. A request for more evidence returns to the Investigator.")
    details(c, 645, 506, 351, "3. Plan from that version",
            "The Recovery Planner checks ownership, proposes the smallest eligible change, and specifies its expected effect, fallback and recovery hold.")
    rect(c, 42, 619, 976, 71, LIGHT_VIOLET, None, 6)
    write(c, 57, 646, "Stale evidence", 15, BOLD, VIOLET)
    paragraph(c, 205, 643, 795,
              "A material change supersedes the finding and invalidates dependent work. Preserve both versions, refresh the evidence and obtain a new review before issuing a revised plan.",
              size=13, leading=18, max_lines=2)
    footer(c, 4, "Worked example  /  backend/fixtures/corrected/scenario-A.compact.json  /  local incident time")


def page_reasoning(c):
    header(c, "05  /  OpenAI integration", "What crosses the model boundary?",
           "Django keeps the incident record. The worker sends a bounded evidence packet and validates every returned proposal.")
    panel(c, 42, 155, 283, 241, "Worker  /  before the call", "Select allowed evidence",
          "Resolve the run, actor scope, time cutoff and role. Strip credentials, personal identifiers and unrelated telemetry.\nReserve the shared token and time budget for this attempt.", GREEN, LIGHT_GREEN)
    panel(c, 388, 155, 284, 241, "Hosted provider", "OpenAI Responses API",
          "Use OPENAI_MODEL, a versioned role prompt and a strict response schema. Set store=false.\nReturn a finding, a plan or a request for more evidence.", VIOLET, LIGHT_VIOLET)
    panel(c, 735, 155, 283, 241, "Worker  /  after the call", "Validate and persist",
          "Resolve each citation against the visible evidence. Check the target and reviewed finding version.\nSave the accepted output, usage, duration and provider request ID.", GREEN, LIGHT_GREEN)
    for left in (325, 672):
        arrow(c, [(left, 269), (left + 58, 269)], VIOLET, 2)
    section(c, 42, 438, "Failure and replay")
    details(c, 42, 475, 297, "Timeout or rate limit",
            "Use bounded, delayed retries within the incident budget. Release the model slot. Surface persistent unavailability as degraded to the operator.", max_lines=6)
    details(c, 377, 475, 295, "Unsupported answer",
            "Reject unknown evidence, disallowed actions and obsolete revisions. Keep review pending and retain the refusal reason with the attempt.", max_lines=6)
    details(c, 711, 475, 307, "Traceable model use",
            "Record model, schema, input digest, outcome and usage. Historical playback reads stored facts. A labelled rules adapter supports degraded operation.", max_lines=6)
    rect(c, 42, 619, 976, 64, LIGHT_AMBER, None, 7)
    write(c, 57, 647, "Execution authority", 15, BOLD, AMBER)
    paragraph(c, 251, 644, 739, "Git and controller operations belong to the executor. Only named, scoped operators can approve findings, authorize the exact merge and close a verified recovery.", size=13, leading=18, max_lines=2)
    footer(c, 5, "Planned provider adapter  /  backend/core/ports/reasoning.py  /  docs/architecture/agents.md")


def page_crash(c):
    header(c, "06  /  Crash recovery", "A worker crash leaves one effective pull request",
           "A durable receipt proves local command acceptance. The worker resolves an uncertain write against an independent provider record.")
    positions = [125, 329, 531, 733, 935]
    y_top, y_end = 191, 530
    for x, name in zip(positions, ["Operator", "Django API", "PostgreSQL", "Worker", "PR provider"]):
        rect(c, x - 82, 145, 164, 47, LIGHT_SLATE, None, 6)
        width = pdfmetrics.stringWidth(name, BOLD, 15)
        write(c, x - width / 2, 174, name, 15, BOLD, INK)
        line(c, x, y_top, x, y_end, RULE)
    def message(y, sender, receiver, label):
        x1, x2 = positions[sender], positions[receiver]
        arrow(c, [(x1, y), (x2, y)], SLATE)
        span = pdfmetrics.stringWidth(label, SANS, 11.4)
        mid = (x1 + x2) / 2
        rect(c, mid - span / 2 - 2, y - 21, span + 4, 17, PAPER)
        write(c, mid - span / 2, y - 8, label, 11.4)
    message(225, 0, 1, "Submit scoped PR intent")
    message(255, 1, 2, "Commit receipt + outbox")
    message(285, 2, 1, "Return stored receipt")
    message(315, 1, 0, "Acknowledge command")
    message(315, 3, 2, "Lease effect E")
    message(346, 3, 4, "Open PR with key E")
    rect(c, 42, 364, 976, 40, LIGHT_AMBER, None, 4)
    write(c, 55, 389, "Interruption", 13, BOLD, AMBER)
    write(c, 160, 389, "The provider has created the PR. The worker stops before recording its external identity.", 13)
    message(436, 3, 2, "Reclaim E after expiry")
    message(467, 3, 4, "Look up E before retry")
    message(498, 4, 3, "Return existing PR identity")
    message(529, 3, 2, "Append outcome, complete E")
    line(c, M, 554, EDGE, 554)
    details(c, 42, 589, 304, "Duplicate command",
            "A scoped duplicate returns its original receipt. A different payload using the same key conflicts.", max_lines=4)
    details(c, 373, 589, 303, "Unknown provider result",
            "When the provider cannot establish the result, keep the action open for reconciliation or named review.", max_lines=4)
    details(c, 704, 589, 314, "Separate merge decision",
            "Opening this PR requires its own authority. H2 approves the exact PR for merge. CI must pass on those revisions.", max_lines=4)
    footer(c, 6, "Planned controlled Git exercise  /  docs/architecture/commands-and-recovery.md")


def page_policy(c):
    header(c, "07  /  Policy and verification", "What must hold before an effect can run?",
           "The domain evaluates the eight gates during planning and again before dispatch. Urgency controls queue order only.")
    for i, (title, desc) in enumerate([
        ("Human recency", "Identify the human, target and age of a recent change."),
        ("Emergency", "Resolve the active emergency change record."),
        ("Self-heal ownership", "Refuse a direct patch that competes with the controller."),
        ("Sync window", "Defer until the permitted change window."),
        ("Idempotency", "Resolve the effect key and any prior outcome."),
        ("Blast radius", "Check scope, expected impact and reversibility."),
        ("Autonomy", "Enforce the current operator-set level and stop epoch."),
        ("Approval", "Bind the authorized reviewer to the exact arguments and revision."),
    ]):
        x, y = M + 248 * (i % 4), 148 + 112 * (i // 4)
        rect(c, x, y, 232, 100, WHITE, RULE, 6)
        write(c, x + 12, y + 23, f"0{i + 1}", 10, BOLD, GREEN)
        write(c, x + 12, y + 46, title, 15, BOLD, INK)
        paragraph(c, x + 12, y + 66, 209, desc, size=12, leading=15, max_lines=3)
    section(c, M, 396, "Independent control work")
    details(c, 42, 429, 300, "Stop and takeover",
            "L0 observes. L1 proposes. L2 requires exact-action approval. L3 permits only eligible reversible, idempotent effects. A shared stop epoch fences new dispatch within one agent step.",
            max_lines=7)
    details(c, 373, 429, 302, "H2 authorizes the merge",
            "Opening a scoped PR is a distinct authorized step. Before merge, recheck the named approval, exact base and head, diff, passing CI and current policy. A rebase requires fresh review.",
            max_lines=7)
    details(c, 704, 429, 313, "H3 requires recovery",
            "Observe the applied revision. Evaluate the original symptom throughout the configured hold. Missing or unhealthy minutes reset the streak. Record the on-call SRE, evidence and budget on closure.",
            max_lines=7)
    rect(c, 42, 610, 976, 80, LIGHT_SLATE, None, 6)
    write(c, 57, 638, "After a failed check", 15, BOLD, SLATE)
    paragraph(c, 247, 636, 753,
              "Case M stays open while errors persist after sync. Reassess urgency and dispatch the Investigator to resolve the remaining mechanism. Case H escalates once after a failed rollback.",
              size=13, leading=18, max_lines=3)
    footer(c, 7, "Autonomy, revocation, applied-revision checks and closure  /  docs/architecture/commands-and-recovery.md")


def page_decisions(c):
    header(c, "08  /  Delivery scope", "What the team can build and prove",
           "Use the existing Django stack. Deliver a reviewed plan on corrected A before attempting the first controlled recovery.")
    section(c, M, 152, "Implementation decisions")
    entries = [
        ("One Django backend and one Next.js console", "Move the Node demo workflow onto authenticated Django routes. Serve the same incident from both replicas."),
        ("Run-scoped evidence and measured coverage", "Hide future data from every role. Separate measured impact, task urgency and the paired-window page decision."),
        ("Atomic outbox and provider reconciliation", "Stop the worker after provider success. Observe one PR and a durable record of the retry."),
        ("Reviewed Git changes for managed targets", "Exercise a held human change, refused direct write, failed CI and an edit that invalidates approval."),
        ("One OpenAI adapter and two bounded roles", "Pin prompts and schemas. Record request ID, latency, token usage and budget consumption across both roles."),
    ]
    for i, (title, body) in enumerate(entries):
        y = 171 + i * 91
        line(c, M, y, 623, y)
        write(c, M, y + 30, f"0{i + 1}", 16, BOLD, GREEN)
        write(c, 83, y + 30, title, 16, BOLD, INK)
        paragraph(c, 83, y + 53, 530, body, size=13, leading=17, max_lines=2)
    rect(c, 649, 144, 369, 484, LIGHT_GREEN, None, 8)
    section(c, 669, 173, "Implementation milestones")
    for i, (title, body) in enumerate([
        ("01  Evidence and identity", "Fix fixture cutoffs and paging coverage. Persist run-scoped evidence, named sessions, receipts and leased work."),
        ("02  First hosted handoff", "Have the Investigator cite corrected A. Commit H1 and inspect the Planner’s proposal through the other replica."),
        ("03  Controlled recovery", "Exercise Git approval, CI, interrupted dispatch, observed sync, healthy hold and named closure."),
        ("04  Full acceptance", "Add live signals, advanced cases, fault replay and failover. Retain evidence for R1–R17, A–R and ten variants."),
    ]):
        details(c, 669, 209 + i * 102, 326, title, body, max_lines=4)
    write(c, M, 666, "Status at checkout 732e97f: fixture and SLO foundations exist. Hosted agents and durable execution are planned.", 13, ink=MUTED)
    footer(c, 8, "Editable architecture and delivery plan  /  docs/architecture/")


def render():
    fonts = Path(reportlab.__file__).parent / "fonts"
    pdfmetrics.registerFont(TTFont(SANS, str(fonts / "Vera.ttf")))
    pdfmetrics.registerFont(TTFont(BOLD, str(fonts / "VeraBd.ttf")))
    guide = OUTPUT / "guide.pdf"
    diagram = OUTPUT / "incident-workflow.png"
    pages = [page_context, page_containers, page_workflow, page_evidence,
             page_reasoning, page_crash, page_policy, page_decisions]
    with TemporaryDirectory(dir=guide.parent) as temp:
        temp_dir = Path(temp)
        pdf = temp_dir / guide.name
        png = temp_dir / diagram.name
        canvas = Canvas(str(pdf), pagesize=(W, H), invariant=1)
        canvas.setTitle("CHA-BAGAN OPS AI | Architecture field guide")
        canvas.setAuthor("CHA-BAGAN OPS AI")
        for page in pages:
            page(canvas)
        canvas.save()
        with pdfium.PdfDocument(str(pdf)) as document:
            page = document[pages.index(page_workflow)]
            bitmap = page.render(scale=2.0)
            bitmap.to_pil().save(png)
            bitmap.close()
            page.close()
        pdf.replace(guide)
        png.replace(diagram)


if __name__ == "__main__":
    render()
