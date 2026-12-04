from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from entrypoints.api import handoff


urlpatterns = [
    path("incidents", handoff.incidents),
    path("incidents/<uuid:incident_id>", handoff.incident),
    path("incidents/<uuid:incident_id>/attribution", handoff.attribution),
    path("operator/login", LoginView.as_view(template_name="operator_login.html"), name="operator-login"),
    path("operator/logout", LogoutView.as_view(), name="operator-logout"),
    path("operator", handoff.incidents, {"html": True}, name="operator-index"),
    path("operator/<uuid:incident_id>", handoff.incident, {"html": True}, name="operator-incident"),
    path("operator/<uuid:incident_id>/attribution", handoff.attribution, {"html": True}, name="operator-review"),
]
