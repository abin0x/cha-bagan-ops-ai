from django.urls import include, path

from entrypoints.api import agent, console, contract, health, slo

urlpatterns = [
    path("", include("entrypoints.api.handoff_urls")),
    path("", slo.page),
    path("healthz", health.healthz),
    path("readyz", health.readyz),
    path("status", health.status),
    path("metrics", health.metrics),
    path("metrics/slo", health.slo_metrics),
    path("services", contract.services),
    path("revisions", contract.revisions),
    path("slo", contract.slo),
    path("observations", contract.observations),
    path("history", console.history),
    path("history/<path:entity>", console.entity_history),
    path("overview", console.overview),
    path("platform-health", console.platform_health),
    path("agent", agent.agent),
    path("api/datasets", slo.datasets),
    path("api/datasets/<str:group>/<str:name>/slo", slo.dataset_slo),
    path("api/datasets/<str:group>/<str:name>/services", slo.dataset_services),
    path("api/datasets/<str:group>/<str:name>/diagnosis", slo.dataset_diagnosis),
]
