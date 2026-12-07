from django.urls import path

from .. import views

urlpatterns = [
    path("", views.companies),
    path("<str:company_id>/", views.company),
    path("<str:company_id>/memberships/", views.memberships),
    *[
        path(
            "<str:company_id>/memberships/<int:membership_id>/" + action + "/",
            views.membership_action,
            {"action": action},
        )
        for action in ("change-role", "deactivate", "reactivate")
    ],
]
