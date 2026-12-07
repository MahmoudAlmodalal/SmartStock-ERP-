# Official frappe_docker images/production target, recipe d2593e8384f725f615e70d0ba236112512c181bb.
FROM frappe/erpnext:v16.62.0@sha256:9126e46a87c021049d1a2db50c4725e22318861806fa02b8a9efc0567e37abf6

WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:0 pyproject.toml apps/smartstock/
COPY --chown=frappe:0 smartstock/ apps/smartstock/smartstock/
RUN env/bin/pip install --disable-pip-version-check --no-deps -e apps/smartstock

ARG SMARTSTOCK_REVISION
LABEL org.opencontainers.image.revision=${SMARTSTOCK_REVISION}
RUN --mount=type=secret,id=apps_json,required=true,uid=1000 env/bin/python - <<'PY'
import json
import os
from importlib.metadata import version
from pathlib import Path

manifest = json.loads(Path("/run/secrets/apps_json").read_text())
installed = json.loads(Path("sites/apps.json").read_text())
revisions = {}
for app in manifest:
    name = app["url"].rsplit("/", 1)[1]
    assert version(name) == installed[name]["version"] == app["branch"].removeprefix("v"), name
    # Frappe's own bench entry has no hash; the base digest attests its release tag.
    if name != "frappe":
        assert installed[name]["resolution"]["commit_hash"] == app["revision"], name
    revisions[name] = app["revision"]
assert revisions.keys() == {"frappe", "erpnext"}
revisions["smartstock"] = os.environ["SMARTSTOCK_REVISION"]
Path("revisions.txt").write_text("".join(f"{name}={sha}\n" for name, sha in revisions.items()))
with Path("sites/apps.txt").open("a") as apps:
    apps.write("smartstock\n")
PY
