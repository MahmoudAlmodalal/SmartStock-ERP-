"""Create private local configuration once. Run from any working directory."""

import os
import secrets
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    os.umask(0o077)
    env = ROOT / ".env"
    if not env.exists():
        template = (ROOT / ".env.example").read_text()
        for name in ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD"):
            template = template.replace(f"{name}=\n", f"{name}={secrets.token_hex(32)}\n")
        with env.open("x") as file:
            file.write(template)

    # Older installations already have a bootstrap password tied to their volume.
    contents = env.read_text()
    old_hosts = "DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1"
    if old_hosts in contents.splitlines():
        env.write_text("\n".join(
            "DJANGO_ALLOWED_HOSTS=smartstock.localhost" if line == old_hosts else line
            for line in contents.splitlines()
        ) + "\n")
    configured = {line.partition("=")[0] for line in contents.splitlines()}
    with env.open("a") as file:
        for name in ("APP_PASSWORD", "MIGRATION_PASSWORD", "TEST_PASSWORD"):
            if name not in configured:
                file.write(f"\n{name}={secrets.token_hex(32)}\n")

    tls = ROOT / ".local/tls"
    tls.mkdir(parents=True, exist_ok=True)
    key, cert = tls / "smartstock.localhost.key", tls / "smartstock.localhost.crt"
    if key.exists() != cert.exists():
        raise SystemExit("Incomplete local TLS pair. Move its files aside before generating a new pair.")
    if not key.exists():
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
             "-days", "365", "-subj", "/CN=smartstock.localhost",
             "-addext", "subjectAltName=DNS:smartstock.localhost",
             "-keyout", str(key), "-out", str(cert)],
            check=True,
        )


if __name__ == "__main__":
    main()
