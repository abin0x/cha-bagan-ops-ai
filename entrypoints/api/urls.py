from django.urls import path

from entrypoints.api import health

urlpatterns = [
    path("healthz", health.healthz),
    path("readyz", health.readyz),
    path("status", health.status),
]
