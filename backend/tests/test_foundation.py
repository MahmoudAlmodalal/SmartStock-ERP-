import os
import subprocess
import sys
from unittest.mock import patch

import pytest
from django.db import OperationalError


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
