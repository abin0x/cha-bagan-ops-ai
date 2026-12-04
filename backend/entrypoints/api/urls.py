from django.urls import include, path

from entrypoints.api import health, slo

urlpatterns = [
    path("", include("entrypoints.api.handoff_urls")),
    path("", slo.page),
    path("healthz", health.healthz),
    path("readyz", health.readyz),
    path("status", health.status),
    path("api/datasets", slo.datasets),
    path("api/datasets/<str:group>/<str:name>/slo", slo.dataset_slo),
    path("api/datasets/<str:group>/<str:name>/services", slo.dataset_services),
]
