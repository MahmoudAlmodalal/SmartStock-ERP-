from django.urls import path

from ..views import browser

urlpatterns = [
    path("csrf/", browser.csrf),
    path("login/", browser.login),
    path("me/", browser.me),
    path("logout/", browser.logout),
]
