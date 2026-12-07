from django.urls import path

from accounts import views

from .health import live, ready

urlpatterns = [
    path("api/v1/auth/csrf/", views.csrf),
    path("api/v1/auth/login/", views.login),
    path("api/v1/auth/me/", views.me),
    path("api/v1/auth/logout/", views.logout),
    path("api/v1/health/live/", live),
    path("api/v1/health/ready/", ready),
]
