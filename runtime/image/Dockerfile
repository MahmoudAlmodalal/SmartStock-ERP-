# Frontend build stage. Node 22.23.5 on Debian bookworm, pinned by digest.
FROM node:22.23.5-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# vite writes ../smartstock/public/frontend, so /src/smartstock/public/frontend
RUN npm run build

# Official frappe_docker images/production target, recipe d2593e8384f725f615e70d0ba236112512c181bb.
FROM frappe/erpnext:v16.62.0@sha256:9126e46a87c021049d1a2db50c4725e22318861806fa02b8a9efc0567e37abf6

# Shared assets and Socket.IO must also belong to a provisioned site.
USER root
RUN sed -i '/^server {$/a\    if (!-f /home/frappe/frappe-bench/sites/$host/site_config.json) { return 404; }' /templates/nginx/frappe.conf.template \
    && grep -Fq 'if (!-f /home/frappe/frappe-bench/sites/$host/site_config.json)' /templates/nginx/frappe.conf.template
USER frappe

WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:0 pyproject.toml apps/smartstock/
COPY --chown=frappe:0 smartstock/ apps/smartstock/smartstock/
RUN env/bin/pip install --disable-pip-version-check --no-deps -e apps/smartstock
COPY --from=frontend --chown=frappe:0 /src/smartstock/public/frontend apps/smartstock/smartstock/public/frontend
# Frappe serves app assets from sites/assets/<app>.
RUN mkdir -p assets sites/assets && ln -sfn ../apps/smartstock/smartstock/public assets/smartstock \
    && ln -sfn ../../apps/smartstock/smartstock/public sites/assets/smartstock

ARG SMARTSTOCK_REVISION
LABEL org.opencontainers.image.revision=${SMARTSTOCK_REVISION}
RUN --mount=type=secret,id=apps_json,required=true,uid=1000 env/bin/python - <<'PY'
import json
import os
import subprocess
from importlib.metadata import version
from pathlib import Path

manifest = json.loads(Path("/run/secrets/apps_json").read_text())
installed = json.loads(Path("sites/apps.json").read_text())
# The official image strips .git. Its attested Frappe tag, release commit and Git blob are documented in the guide.
frappe_blob = subprocess.check_output(["git", "hash-object", "apps/frappe/frappe/__init__.py"], text=True).strip()
assert frappe_blob == "8861a654e4cc4c54bceaef8b25a0705036727da8", "Frappe release source mismatch"
upstream = {
    "frappe": "042b58972f7c9292cbf629e4fbac336d29391195",
    "erpnext": installed["erpnext"]["resolution"]["commit_hash"],
}
revisions = {}
for app in manifest:
    name = app["url"].rsplit("/", 1)[1]
    assert version(name) == installed[name]["version"] == app["branch"].removeprefix("v"), name
    assert upstream[name] == app["revision"], f"{name} source revision mismatch"
    revisions[name] = upstream[name]
assert revisions.keys() == upstream.keys()
revisions["smartstock"] = os.environ["SMARTSTOCK_REVISION"]
Path("revisions.txt").write_text("".join(f"{name}={sha}\n" for name, sha in revisions.items()))
Path("sites/apps.txt").write_text("\n".join(revisions) + "\n")
PY
