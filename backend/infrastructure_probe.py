"""Probe the private Gunicorn socket for Compose startup ordering."""

import socket
from http.client import HTTPResponse

from django.conf import settings

host = settings.ALLOWED_HOSTS[0].lstrip(".")
with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(3)
    sock.connect("/run/smartstock/backend.sock")
    sock.sendall(
        f"GET /api/v1/health/ready/ HTTP/1.0\r\nHost: {host}\r\n"
        "X-Forwarded-Proto: https\r\n\r\n".encode("ascii")
    )
    response = HTTPResponse(sock)
    response.begin()
    raise SystemExit(response.status != 200)
