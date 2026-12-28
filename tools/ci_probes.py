"""Choose isolated smoke probes and retain only their outcomes and image identity."""
import json
import os
import re
import sys
from pathlib import Path


# Each profile starts from fresh sites. Some use the same fixture names and
# deliberately change balances, so concatenating all markers is unsafe.
PROFILES = {
    "standard": "",
    "register": "register",
    "release": (
        "pilot-native pilot-operators pilot-operator-reads pilot-overlap-prep pilot-overlap-smoke "
        "putaway-race putaway-race-restore putaway-split putaway-preview-http putaway-preview-panel "
        "tracked-counts-https tracked-counts-panel partial-bill-catalog partial-bill-native-preview "
        "partial-bill-race partial-bill-replay"
    ),
    "rates": "partial-bill-native-preview partial-bill-multi-rate partial-bill-multi-browser",
    "seed": "pilot-complete-seed pilot-complete-reads",
    "width": "pilot-width",
    "sale": "pilot-native pilot-sale pilot-browser",
    "mobile": (
        "pilot-native pilot-assigned-mobile pilot-assigned-reference "
        "pilot-assigned-supervisor-ui pilot-assigned-return"
    ),
}


def flags(event, ref, message, profile):
    if event == "push" and ref == "dot/smartstock-hardening":
        return " ".join(re.findall(r"\[[a-z0-9-]+-ci\]", message))
    if event != "workflow_dispatch":
        return ""
    if profile not in PROFILES:
        raise ValueError("Unknown release profile")
    return " ".join(f"[{name}-ci]" for name in PROFILES[profile].split())


def report(steps, sha, build_log):
    digest = re.search(r"^manifest_digest=(sha256:[a-f0-9]{64})$", build_log, re.M)
    return {
        "commit": sha,
        "digest": digest.group(1) if digest else None,
        "checks": {key: value["outcome"] for key, value in steps.items()},
    }


def main():
    env = os.environ
    if sys.argv[1] == "select":
        event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
        message = (event.get("head_commit") or {}).get("message", "")
        markers = flags(env["GITHUB_EVENT_NAME"], env["GITHUB_REF_NAME"], message,
                        (event.get("inputs") or {}).get("profile", "standard"))
        print("markers=" + markers)
        return
    log = Path("/tmp/build.log")
    evidence = report(json.loads(env["RESULTS"]), env["GITHUB_SHA"],
                      log.read_text() if log.exists() else "")
    with open(env["GITHUB_STEP_SUMMARY"], "a") as summary:
        print("### Native checks", evidence["commit"], evidence["digest"] or "image unverified",
              sep="\n\n", file=summary)
        for name, result in evidence["checks"].items():
            print(f"- {name} — {result}", file=summary)
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
