"""Tests for smartstock.evidence_bundle_wiring (#35)."""

import copy

from smartstock.evidence_bundle_wiring import (
    evidence_status, export_manifest, load_bundle, persist_bundle)
from smartstock.rehearsal_wiring import run_rehearsal

REHEARSAL = {
    "smartstock_e2e_enabled": True,
    "smartstock_rehearsal": {
        "enabled": True, "environment": "rehearsal",
        "candidate_revision": "74855b0", "actor": "ops@example.com",
    },
}
CONFIG = {"smartstock_evidence_bundle": {
    "enabled": True, "candidate_revision": "74855b0"}}
SCENARIOS = [{"id": "E2E-001", "steps": [
    {"endpoint": "catalog_preview", "payload": {"api_token": "x"}}]}]


class FakeCallSite:
    def status(self):
        return {"booted": True, "route_count": 5}


class FakeStore:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def put(self, key, payload):
        self.data[key] = payload


def make_bundle():
    result = run_rehearsal(REHEARSAL, FakeCallSite(), SCENARIOS,
                           lambda e, p, k: {"ok": True})
    assert result["ok"] is True
    return result["bundle"]


def test_unconfigured_fail_closed():
    bundle = make_bundle()
    for bad in ({}, {"smartstock_evidence_bundle": {"enabled": 1}},
                {"smartstock_evidence_bundle": {
                    "enabled": True, "candidate_revision": "nope!"}}):
        assert persist_bundle(bad, FakeStore(), bundle)["error"] == \
            "evidence_bundle_not_configured"
    assert evidence_status({})["configured"] is False
    assert evidence_status(CONFIG)["configured"] is True


def test_persist_load_manifest_round_trip():
    store, bundle = FakeStore(), make_bundle()
    result = persist_bundle(CONFIG, store, bundle)
    assert result["ok"] is True and result["already_present"] is False
    assert result["human_acceptance_required"] is True
    assert result["key"].endswith(bundle["fingerprint"] + ".json")
    again = persist_bundle(CONFIG, store, bundle)
    assert again["already_present"] is True
    loaded = load_bundle(CONFIG, store, bundle["fingerprint"])
    assert loaded["bundle"] == bundle
    manifest = export_manifest(
        CONFIG, store, bundle["fingerprint"])["manifest"]
    assert manifest["candidate_revision"] == "74855b0"
    assert manifest["record_count"] == 1
    assert manifest["all_passed"] is True
    assert "actor" not in manifest and "records" not in manifest


def test_wrong_revision_and_tamper_refused():
    store, bundle = FakeStore(), make_bundle()
    other = {"smartstock_evidence_bundle": {
        "enabled": True, "candidate_revision": "acf0b27"}}
    assert persist_bundle(other, store, bundle)["error"] == \
        "evidence_bundle_invalid"
    tampered = copy.deepcopy(bundle)
    tampered["records"][0]["fingerprint"] = "0" * 64
    assert persist_bundle(CONFIG, store, tampered)["error"] == \
        "evidence_bundle_invalid"
    assert store.data == {}


def test_secret_value_refused():
    store, bundle = FakeStore(), make_bundle()
    leaky = copy.deepcopy(bundle)
    leaky["records"][0]["payloads"][0]["api_token"] = "real-secret"
    # fingerprint does not cover payloads; secret scan must catch it
    assert persist_bundle(CONFIG, store, leaky)["error"] == \
        "evidence_bundle_invalid"
    assert store.data == {}


def test_conflict_and_corrupt_read():
    store, bundle = FakeStore(), make_bundle()
    key = "smartstock-evidence/" + bundle["fingerprint"] + ".json"
    store.data[key] = b"different"
    assert persist_bundle(CONFIG, store, bundle)["error"] == \
        "evidence_bundle_conflict"
    assert load_bundle(CONFIG, store,
                       bundle["fingerprint"])["error"] == \
        "evidence_bundle_unverified"
    assert load_bundle(CONFIG, FakeStore(), "a" * 64)["error"] == \
        "evidence_bundle_missing"
    assert load_bundle(CONFIG, store, "../etc")["error"] == \
        "evidence_bundle_invalid"


def test_store_unavailable():
    bundle = make_bundle()
    assert persist_bundle(CONFIG, object(), bundle)["error"] == \
        "evidence_store_unavailable"

    class Broken:
        def get(self, key):
            raise RuntimeError("down")

        def put(self, key, payload):
            raise RuntimeError("down")

    assert persist_bundle(CONFIG, Broken(), bundle)["error"] == \
        "evidence_store_unavailable"
