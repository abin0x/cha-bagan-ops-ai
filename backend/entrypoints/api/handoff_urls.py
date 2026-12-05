from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from entrypoints.api import automation, guarded, handoff, trajectory


urlpatterns = [
    path("commands/<path:key>", handoff.command_receipt),
    path("agent/fault-replay", handoff.fault_replay),
    path("control/kill-switch", automation.control),
    path("incidents/<uuid:incident_id>/takeover", automation.control),
    path("incidents", handoff.incidents),
    path("incidents/<uuid:incident_id>", handoff.incident),
    path("incidents/<uuid:incident_id>/trajectory", trajectory.trajectory),
    path("incidents/<uuid:incident_id>/attribution", handoff.attribution),
    path("incidents/<uuid:incident_id>/plan-edits", handoff.plan_edits),
    path("incidents/<uuid:incident_id>/actions", handoff.actions),
    path("incidents/<uuid:incident_id>/approvals", handoff.approvals),
    path("incidents/<uuid:incident_id>/verification", handoff.verification),
    path("incidents/<uuid:incident_id>/closure", handoff.closure),
    path("incidents/<uuid:incident_id>/autonomy", guarded.autonomy),
    path("incidents/<uuid:incident_id>/route-actions", guarded.route_actions),
    path("operator/login", LoginView.as_view(template_name="operator_login.html"), name="operator-login"),
    path("operator/logout", LogoutView.as_view(), name="operator-logout"),
    path("operator", handoff.incidents, {"html": True}, name="operator-index"),
    path("operator/control/kill-switch", automation.control, {"html": True}, name="operator-kill-switch"),
    path("operator/<uuid:incident_id>", handoff.incident, {"html": True}, name="operator-incident"),
    path("operator/<uuid:incident_id>/takeover", automation.control, {"html": True}, name="operator-takeover"),
    path("operator/<uuid:incident_id>/attribution", handoff.attribution, {"html": True}, name="operator-review"),
    path("operator/<uuid:incident_id>/plan-edits", handoff.plan_edits, {"html": True}, name="operator-plan-edit"),
    path("operator/<uuid:incident_id>/actions", handoff.actions, {"html": True}, name="operator-release"),
    path("operator/<uuid:incident_id>/approvals", handoff.approvals, {"html": True}, name="operator-approve-merge"),
    path("operator/<uuid:incident_id>/verification", handoff.verification, {"html": True}, name="operator-verify"),
    path("operator/<uuid:incident_id>/closure", handoff.closure, {"html": True}, name="operator-close"),
    path("operator/<uuid:incident_id>/autonomy", guarded.autonomy, {"html": True}, name="operator-autonomy"),
    path("operator/<uuid:incident_id>/route-actions", guarded.route_actions, {"html": True},
         name="operator-route-actions"),
]
