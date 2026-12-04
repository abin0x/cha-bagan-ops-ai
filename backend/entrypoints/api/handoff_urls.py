from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from entrypoints.api import handoff


urlpatterns = [
    path("incidents", handoff.incidents),
    path("incidents/<uuid:incident_id>", handoff.incident),
    path("incidents/<uuid:incident_id>/attribution", handoff.attribution),
    path("incidents/<uuid:incident_id>/actions", handoff.actions),
    path("incidents/<uuid:incident_id>/approvals", handoff.approvals),
    path("incidents/<uuid:incident_id>/verification", handoff.verification),
    path("incidents/<uuid:incident_id>/closure", handoff.closure),
    path("operator/login", LoginView.as_view(template_name="operator_login.html"), name="operator-login"),
    path("operator/logout", LogoutView.as_view(), name="operator-logout"),
    path("operator", handoff.incidents, {"html": True}, name="operator-index"),
    path("operator/<uuid:incident_id>", handoff.incident, {"html": True}, name="operator-incident"),
    path("operator/<uuid:incident_id>/attribution", handoff.attribution, {"html": True}, name="operator-review"),
    path("operator/<uuid:incident_id>/actions", handoff.actions, {"html": True}, name="operator-release"),
    path("operator/<uuid:incident_id>/approvals", handoff.approvals, {"html": True}, name="operator-approve-merge"),
    path("operator/<uuid:incident_id>/verification", handoff.verification, {"html": True}, name="operator-verify"),
    path("operator/<uuid:incident_id>/closure", handoff.closure, {"html": True}, name="operator-close"),
]
