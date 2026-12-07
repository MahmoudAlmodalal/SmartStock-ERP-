import os
import subprocess
import sys
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction

from accounts.models import User


@pytest.mark.django_db
def test_email_identity():
    assert get_user_model() is User
    user = User.objects.create_user("  Ada@Example.com  ", "local-test")
    assert user.email == "ada@example.com"
    assert user.check_password("local-test") and user.password != "local-test"
    assert user.is_active and not user.is_staff and not user.is_superuser
    assert User.objects.get_by_natural_key(" ADA@example.com ") == user
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user("ADA@example.COM")
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.bulk_create([User(email=" ADA@example.com ")])
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.bulk_create([User(email="\tada@example.com")])
    with pytest.raises(ValidationError):
        User.objects.create_user("invalid")


@pytest.mark.django_db
def test_superuser():
    user = User.objects.create_superuser("admin@example.com", "local-test")
    assert user.is_staff and user.is_superuser and user.is_active
    assert user.check_password("local-test")
    for flag in ("is_staff", "is_superuser"):
        with pytest.raises(ValueError, match=flag):
            User.objects.create_superuser("another@example.com", **{flag: False})


def test_live_without_database(client):
    response = client.get("/api/v1/health/live/")
    assert response.status_code == 200 and response.json() == {"status": "live"}
    assert client.post("/api/v1/health/live/").status_code == 405


@pytest.mark.django_db
def test_ready(client):
    response = client.get("/api/v1/health/ready/")
    assert response.status_code == 200 and response.json() == {"status": "ready"}


def test_readiness_outage(client):
    with patch(
        "config.health.connection.cursor",
        side_effect=OperationalError("private detail"),
    ):
        response = client.get("/api/v1/health/ready/")
    assert response.status_code == 503 and response.json() == {"status": "unavailable"}


@pytest.mark.parametrize("name", ["DJANGO_SECRET_KEY", "DJANGO_ALLOWED_HOSTS"])
def test_missing_production_config(name):
    env = os.environ.copy()
    env.pop(name, None)
    result = subprocess.run(
        [sys.executable, "manage.py", "check", "--settings=config.settings.production"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0 and f"{name} is required" in result.stderr
