"""Tests for smartstock.evidence_store_wiring (#35)."""

import os

import pytest

from smartstock.evidence_bundle_wiring import (
    export_manifest, load_bundle, persist_bundle)
from smartstock.evidence_store_wiring import (
    EvidenceStoreError, build_evidence_store, store_status)
from smartstock.rehearsal_wiring import run_rehearsal

KEY = "smartstock-evidence/" + "a" * 64 + ".json"
BUNDLE_CONFIG = {"smartstock_evidence_bundle": {
    "enabled": True, "candidate_revision": "74855b0"}}
REHEARSAL = {
    "smartstock_e2e_enabled": True,
    "smartstock_rehearsal": {
        "enabled": True, "environment": "rehearsal",
        "candidate_revision": "74855b0", "actor": "ops@example.com",
    },
}


def config(root):
    return {"smartstock_evidence_store": {
        "enabled": True, "root": str(root)}}


def test_unconfigured_fail_closed(tmp_path):
    for bad in ({}, {"smartstock_evidence_store": {"enabled": 1,
                                                   "root": str(tmp_path)}},
                {"smartstock_evidence_store": {"enabled": True,
                                               "root": "relative"}},
                {"smartstock_evidence_store": {"enabled": True,
                                               "root": "/no/such/dir"}},
                {"smartstock_evidence_store": {"enabled": True,
                                               "root": str(tmp_path)
                                               + "/../etc"}}):
        assert build_evidence_store(bad) is None
    status = store_status(config(tmp_path))
    assert status["configured"] is True
    assert status["root_exists"] is True
    assert str(tmp_path) not in str(status)
    assert status["human_acceptance_required"] is True


def test_put_get_round_trip_atomic(tmp_path):
    store = build_evidence_store(config(tmp_path))
    assert store.get(KEY) is None
    store.put(KEY, b'{"ok":true}')
    assert store.get(KEY) == b'{"ok":true}'
    store.put(KEY, b'{"ok":true}')  # idempotent rewrite
    entries = list((tmp_path / "smartstock-evidence").iterdir())
    assert [e.name for e in entries] == ["a" * 64 + ".json"]


def test_key_shape_refused(tmp_path):
    store = build_evidence_store(config(tmp_path))
    for bad in ("../etc/passwd", "/etc/passwd",
                "smartstock-evidence/../secret.json",
                "other/" + "a" * 64 + ".json",
                "smartstock-evidence/" + "a" * 63 + ".json",
                "smartstock-evidence/" + "A" * 64 + ".json",
                "smartstock-evidence/" + "a" * 64 + ".txt", None, 7):
        with pytest.raises(EvidenceStoreError):
            store.get(bad)
        with pytest.raises(EvidenceStoreError):
            store.put(bad, b"x")
    assert list(tmp_path.iterdir()) == []


def test_payload_refused(tmp_path):
    store = build_evidence_store(config(tmp_path))
    for bad in (b"", "text", None, b"x" * 1_048_577):
        with pytest.raises(EvidenceStoreError):
            store.put(KEY, bad)


def test_symlink_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (tmp_path / "smartstock-evidence").symlink_to(outside)
    store = build_evidence_store(config(tmp_path))
    with pytest.raises(EvidenceStoreError):
        store.put(KEY, b"x")
    assert list(outside.iterdir()) == []


def test_bundle_end_to_end(tmp_path):
    class CallSite:
        def status(self):
            return {"booted": True, "route_count": 5}

    result = run_rehearsal(
        REHEARSAL, CallSite(),
        [{"id": "E2E-001", "steps": [
            {"endpoint": "catalog_preview", "payload": {}}]}],
        lambda e, p, k: {"ok": True})
    bundle = result["bundle"]
    store = build_evidence_store(config(tmp_path))
    persisted = persist_bundle(BUNDLE_CONFIG, store, bundle)
    assert persisted["ok"] is True
    assert persist_bundle(BUNDLE_CONFIG, store,
                          bundle)["already_present"] is True
    loaded = load_bundle(BUNDLE_CONFIG, store, bundle["fingerprint"])
    assert loaded["bundle"] == bundle
    manifest = export_manifest(
        BUNDLE_CONFIG, store, bundle["fingerprint"])["manifest"]
    assert manifest["record_count"] == 1
    if os.name == "posix":
        mode = (tmp_path / "smartstock-evidence").stat().st_mode
        assert mode & 0o077 == 0
