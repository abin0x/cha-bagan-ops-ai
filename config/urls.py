from django.urls import include, path

urlpatterns = [path("", include("entrypoints.api.urls"))]
