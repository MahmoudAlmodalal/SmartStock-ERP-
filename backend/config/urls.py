from django.urls import include, path

from .health import live, ready

urlpatterns = [
    path("api/v1/companies/", include("companies.urls.browser")),
    path("api/v1/auth/", include("accounts.urls.browser")),
    path("api/v1/health/live/", live),
    path("api/v1/health/ready/", ready),
]
