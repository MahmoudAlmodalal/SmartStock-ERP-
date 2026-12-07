from uuid import uuid4

import pytest
from django.test import Client

from companies.models import AuditEvent, CompanyMembership
from companies.services import CompanyError, authorize, mutate, rename
from tests.factories.company import new_company, user

pytestmark = pytest.mark.django_db
ROOT = "/api/v1/companies/"


def code(response, status):
    assert response.status_code == status
    return response.json()["error"]["code"]


def test_discovery_isolation_and_session(client):
    owner = user("both")
    second = user("only-b")
    first, other = new_company(owner, "A"), new_company(second, "B")
    foreign = mutate(second, other.pk, "add", role="viewer", email=owner.email)
    a, b = ROOT + str(first.pk) + "/", ROOT + str(other.pk) + "/"
    assert code(client.get(ROOT), 403) == "authentication_required"
    client.force_login(owner)
    assert code(client.get(ROOT + "invalid/"), 403) == "permission_denied"
    assert [c["role"] for c in client.get(ROOT).json()["companies"]] == [
        "owner",
        "viewer",
    ]
    assert client.get(b).json()["capabilities"] == ["company.view"]
    assert [
        m["email"] for m in client.get(a + "memberships/").json()["memberships"]
    ] == [owner.email]
    assert (
        code(
            client.post(
                a + f"memberships/{foreign.pk}/deactivate/",
                {},
                content_type="application/json",
            ),
            404,
        )
        == "membership_not_found"
    )
    assert (
        code(client.patch(b, {"name": "C"}, content_type="application/json"), 403)
        == "permission_denied"
    )
    assert code(client.get(b + "memberships/"), 403) == "permission_denied"
    for field in ["user_id", "company_id", "is_active", "is_superuser", "is_staff"]:
        assert (
            code(
                client.patch(
                    a, {"name": "wrong", field: 1}, content_type="application/json"
                ),
                400,
            )
            == "validation_error"
        )
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(owner)
    assert (
        code(csrf_client.patch(a, {"name": "C"}, content_type="application/json"), 403)
        == "csrf_failed"
    )
    client.force_login(second)
    assert (
        client.get(a).json()
        == client.get(ROOT + str(uuid4()) + "/").json()
        == {"error": {"code": "permission_denied"}}
    )
    with pytest.raises(CompanyError, match="permission_denied"):
        authorize(second, other.pk, "future.capability")
    client.force_login(user("platform", is_superuser=True, is_staff=True))
    assert client.get(ROOT).json() == {"companies": []}
    assert code(client.get(a), 403) == "permission_denied"
    client.force_login(owner)
    mutate(second, other.pk, "deactivate", membership_id=foreign.pk)
    first.is_active = False
    first.save()
    assert client.get(ROOT).json() == {"companies": []}
    assert code(client.get(a), 403) == code(client.get(b), 403) == "permission_denied"
    assert client.get("/api/v1/auth/me/").status_code == 200
    inactive = user("disabled", is_active=False)
    client.force_login(inactive)
    assert code(client.get(ROOT), 403) == "authentication_required"


def test_admin_management_and_audit(client):
    owner, admin, employee = user("owner"), user("admin"), user("employee")
    company = new_company(owner, "A")
    owner_member = CompanyMembership.objects.get(company=company)
    admin_member = mutate(owner, company.pk, "add", email=admin.email, role="admin")
    base = ROOT + str(company.pk) + "/memberships/"
    client.force_login(admin)

    def post(path="", **body):
        return client.post(base + path, body, content_type="application/json")

    for action, body in [
        ("deactivate", {}),
        ("reactivate", {}),
        ("change-role", {"role": "admin"}),
    ]:
        assert (
            code(post(f"{owner_member.pk}/{action}/", **body), 403)
            == "permission_denied"
        )
    assert (
        code(post(f"{admin_member.pk}/change-role/", role="owner"), 403)
        == "permission_denied"
    )
    assert code(post(email=employee.email, role="owner"), 403) == "permission_denied"
    for email in [user("inactive", is_active=False).email, "missing@example.com"]:
        assert code(post(email=email, role="viewer"), 400) == "account_unavailable"
    assert code(post(email=employee.email, role="custom"), 400) == "validation_error"
    response = post(email="  " + employee.email.upper(), role="warehouse_employee")
    assert response.status_code == 201
    ident = response.json()["id"]
    assert (
        code(post(email=employee.email, role="viewer"), 409) == "duplicate_membership"
    )
    assert post(f"{ident}/change-role/", role="viewer").status_code == 200
    for action in ["deactivate", "deactivate", "reactivate", "reactivate"]:
        assert post(f"{ident}/{action}/").status_code == 200
    assert AuditEvent.objects.filter(target=str(ident), actor=admin).count() == 4
    assert (
        code(post(f"{ident}/change-role/", role="admin", user_id=owner.pk), 400)
        == "validation_error"
    )
    client.force_login(owner)
    assert code(post(f"{owner_member.pk}/deactivate/"), 409) == "last_owner_required"
    assert (
        code(post(f"{owner_member.pk}/change-role/", role="viewer"), 409)
        == "last_owner_required"
    )
    rename(admin, company.pk, " New name ")
    assert AuditEvent.objects.get(action="company.update").after == {"name": "New name"}
