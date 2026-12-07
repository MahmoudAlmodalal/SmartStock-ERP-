from datetime import timedelta
from secrets import token_urlsafe

import pytest
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from accounts.models import User

ROOT = "/api/v1/auth/"
ORIGIN = "https://testserver"
pytestmark = pytest.mark.django_db


def call(client, method, endpoint, *, token="", origin=ORIGIN, data=None):
    response = getattr(client, method)(
        ROOT + endpoint + "/",
        data=data,
        content_type="application/json",
        secure=True,
        headers={"Origin": origin, "X-CSRFToken": token},
    )
    assert "no-store" in response.headers["Cache-Control"]
    return response


def bootstrap(client):
    response = call(client, "get", "csrf")
    token = response.json()["csrfToken"]
    assert token != response.cookies["csrftoken"].value
    return token


@pytest.fixture
def account():
    password = " " + token_urlsafe() + " "
    user = User.objects.create_user("ada@example.com", password)
    return user, {"email": " ADA@example.COM ", "password": password}


def test_session_lifecycle(account):
    user, credentials = account
    client = Client(enforce_csrf_checks=True)
    token = bootstrap(client)
    anonymous_key = client.session.session_key
    response = call(client, "post", "login", data=credentials, token=token)
    assert response.status_code == 200
    fresh = response.json()["csrfToken"]
    identity = {"user": {"id": user.pk, "email": user.email}}
    assert response.json() == {**identity, "csrfToken": fresh}
    cookie = response.cookies["sessionid"]
    assert cookie["secure"] and cookie["httponly"] and cookie["samesite"] == "Lax"
    assert not cookie["domain"] and cookie["path"] == "/"
    assert cookie.value != anonymous_key
    assert not Session.objects.filter(pk=anonymous_key).exists()
    assert call(client, "get", "me").json() == identity
    wrong_method = call(client, "get", "logout")
    assert wrong_method.status_code == 405 and wrong_method["Allow"] == "POST"
    assert wrong_method.json()["error"]["code"] == "method_not_allowed"
    for bad, origin in [("", ORIGIN), (token, ORIGIN), (fresh, "https://other.test")]:
        failed = call(client, "post", "logout", token=bad, origin=origin)
        assert (
            failed.status_code == 403
            and failed.json()["error"]["code"] == "csrf_failed"
        )
    assert call(client, "get", "me").json() == identity
    other = Client(enforce_csrf_checks=True)
    password = token_urlsafe()
    second = User.objects.create_user("ben@example.com", password)
    call(
        other,
        "post",
        "login",
        token=bootstrap(other),
        data={"email": second.email, "password": password},
    )
    for _ in range(2):
        assert call(client, "post", "logout", token=fresh).status_code == 204
    assert not Session.objects.filter(pk=cookie.value).exists()
    assert (
        call(client, "get", "me").json()["error"]["code"] == "authentication_required"
    )
    assert call(other, "get", "me").json()["user"]["email"] == second.email


def test_password_boundaries(client):
    password = "🔑" * 4096
    user = User.objects.create_user("limits@example.com", password)
    for invalid in ("", password + "x"):
        with pytest.raises(ValidationError):
            User.objects.create_user("invalid@example.com", invalid)
        with pytest.raises(ValidationError):
            user.set_password(invalid)
        assert (
            call(
                client, "post", "login", data={"email": user.email, "password": invalid}
            ).status_code
            == 400
        )
    assert (
        call(
            client, "post", "login", data={"email": user.email, "password": password}
        ).status_code
        == 200
    )


def test_session_cleanup_keeps_active_sessions():
    now = timezone.now()
    for key, days in [("expired", -1), ("active", 1)]:
        Session.objects.create(
            session_key=key, session_data="", expire_date=now + timedelta(days=days)
        )
    call_command("clearsessions")
    assert list(Session.objects.values_list("session_key", flat=True)) == ["active"]


def test_anonymous_csrf_and_validation(account):
    _, credentials = account
    client = Client(enforce_csrf_checks=True)
    token = bootstrap(client)
    for bad, origin in [
        ("", ORIGIN),
        ("invalid", ORIGIN),
        (token, "https://other.test"),
    ]:
        response = call(
            client, "post", "login", data=credentials, token=bad, origin=origin
        )
        assert (
            response.status_code == 403
            and response.json()["error"]["code"] == "csrf_failed"
        )
    for data in [
        "{",
        "[]",
        {},
        {"email": 4, "password": []},
        {"email": "bad", "password": "x"},
    ]:
        response = call(client, "post", "login", data=data, token=token)
        assert (
            response.status_code == 400
            and response.json()["error"]["code"] == "validation_error"
        )


def test_generic_credentials(account):
    user, credentials = account
    client = Client(enforce_csrf_checks=True)
    token = bootstrap(client)
    for data in [
        {**credentials, "email": "unknown@example.org"},
        {**credentials, "password": credentials["password"].strip()},
        credentials,
    ]:
        if data == credentials:
            user.is_active = False
            user.save()
        response = call(client, "post", "login", data=data, token=token)
        assert response.status_code == 403
        assert response.json() == {"error": {"code": "invalid_credentials"}}


@pytest.mark.parametrize("cause", ["expired", "deactivated"])
def test_session_loses_access(account, cause):
    user, credentials = account
    client = Client(enforce_csrf_checks=True)
    token = bootstrap(client)
    login = call(client, "post", "login", data=credentials, token=token)
    if cause == "expired":
        Session.objects.filter(pk=client.session.session_key).update(
            expire_date=timezone.now() - timedelta(seconds=1)
        )
    else:
        user.is_active = False
        user.save()
    response = call(client, "get", "me")
    assert (
        response.status_code == 403
        and response.json()["error"]["code"] == "authentication_required"
    )
    if cause == "deactivated":
        user.is_active = True
        user.save()
        assert call(client, "get", "me").status_code == 403
        assert (
            call(
                client, "post", "login", data=credentials, token=bootstrap(client)
            ).status_code
            == 200
        )
        assert call(client, "get", "me").status_code == 200
        return
    assert (
        call(client, "post", "logout", token=login.json()["csrfToken"]).status_code
        == 204
    )
