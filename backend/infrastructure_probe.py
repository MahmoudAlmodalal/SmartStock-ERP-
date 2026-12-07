"""Probe the private Gunicorn socket for Compose startup ordering."""

import socket
from http.client import HTTPResponse

with socket.socket(socket.AF_UNIX) as sock:
    sock.settimeout(3)
    sock.connect("/run/smartstock/backend.sock")
    sock.sendall(b"GET /api/v1/health/ready/ HTTP/1.0\r\nHost: localhost\r\n\r\n")
    response = HTTPResponse(sock)
    response.begin()
    raise SystemExit(response.status != 200)
