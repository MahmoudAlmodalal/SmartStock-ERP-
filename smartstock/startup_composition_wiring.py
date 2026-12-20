"""Host startup composition binding for SmartStock preview (#35).

One fail-closed place a deployed host wires together at startup:
the preview boot call site, the filesystem evidence store, and the
rehearsal -> evidence-bundle persistence path.  Until now each piece
had to be built and injected by hand in the right order.

* the composition itself needs explicit host config --
  ``smartstock_host_startup`` with ``enabled`` exactly ``True`` --
  on top of every lower-layer config; a payload can never enable it;
* site config and handlers come only from host values or zero-arg
  host providers, resolved once at startup; the *same* resolved
  config dict feeds boot, store, rehearsal and bundle layers, so a
  rotated config cannot split them;
* ``require_evidence_store`` (default ``True``) refuses startup
  before any route is added when the evidence store cannot be
  built; setting it exactly ``False`` boots without a store, and
  rehearsal persistence then refuses instead of dropping evidence;
* startup is exactly-once and serialised; a second call is a no-op
  report, never a second boot or a second store;
* ``run_rehearsal_and_persist`` runs only after a successful
  startup, against the booted call site, and persists the verified
  bundle through the composed store; the result is counts-only
  (fingerprint, record count, stored/already-present) and human
  acceptance is always still required;
* status is counts/booleans only -- never paths, config values,
  handlers or secrets.

Preview-only: no business writes; evidence bundles are the only
thing persisted, through the already-guarded store.
"""

from __future__ import annotations

import threading
from typing import Any

from smartstock.boot_callsite_wiring import BootCallSite
from smartstock.evidence_bundle_wiring import (
    evidence_status, persist_bundle)
from smartstock.evidence_store_wiring import (
    build_evidence_store, store_status)
from smartstock.rehearsal_wiring import rehearsal_status, run_rehearsal

_CONFIG_KEY = "smartstock_host_startup"


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True,
            "human_acceptance_required": True}


def _composition_config(site_config: Any) -> dict | None:
    """Validated composition config, else None (fail closed)."""
    if not isinstance(site_config, dict):
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None
    require = config.get("require_evidence_store", True)
    if require is not True and require is not False:
        return None
    return config


def _resolve(value: Any, kind: type) -> Any:
    """A host value, or a zero-arg host provider returning one."""
    if callable(value):
        try:
            value = value()
        except Exception:
            return None
    return value if isinstance(value, kind) else None


class HostStartup:
    """Composed deployed-host startup; boots at most once."""

    def __init__(self, site_config: Any, handlers: Any, *,
                 register_shutdown: Any = None) -> None:
        self._site_config = site_config
        self._handlers = handlers
        self._register_shutdown = register_shutdown
        self._lock = threading.Lock()
        self._attempts = 0
        self._started = False
        self._resolved_config: dict | None = None
        self._callsite: BootCallSite | None = None
        self._store: Any = None
        self._last_error: str | None = None

    def startup(self, app: Any) -> dict[str, Any]:
        """Build the store and boot preview routes exactly once."""
        with self._lock:
            if self._started:
                return {"ok": True, "preview_only": True,
                        "already_started": True,
                        "human_acceptance_required": True,
                        **self._counts()}
            self._attempts += 1
            site_config = _resolve(self._site_config, dict)
            if site_config is None:
                return self._fail("startup_config_unavailable")
            config = _composition_config(site_config)
            if config is None:
                return self._fail("startup_not_configured")
            handlers = _resolve(self._handlers, dict)
            if handlers is None:
                return self._fail("startup_handlers_unavailable")
            store = build_evidence_store(site_config)
            if store is None and \
                    config.get("require_evidence_store", True):
                return self._fail("evidence_store_unavailable")
            callsite = BootCallSite(
                site_config, handlers,
                register_shutdown=self._register_shutdown)
            result = callsite.startup(app)
            if result.get("ok") is not True:
                code = result.get("error")
                return self._fail(
                    code if isinstance(code, str) else "boot_failed",
                    result.get("status", 503))
            self._resolved_config = site_config
            self._callsite = callsite
            self._store = store
            self._started = True
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_started": False,
                    "human_acceptance_required": True,
                    **self._counts()}

    def run_rehearsal_and_persist(self, scenarios: Any,
                                  dispatch: Any) -> dict[str, Any]:
        """Rehearse against the booted stack and persist evidence."""
        with self._lock:
            if not self._started or self._resolved_config is None \
                    or self._callsite is None:
                return self._fail("startup_not_completed")
            if self._store is None:
                return self._fail("evidence_store_unavailable")
            site_config = self._resolved_config
            callsite = self._callsite
            store = self._store
        result = run_rehearsal(site_config, callsite, scenarios, dispatch)
        if result.get("ok") is not True:
            code = result.get("error")
            return self._fail(
                code if isinstance(code, str) else "rehearsal_failed",
                result.get("status", 503))
        bundle = result.get("bundle")
        persisted = persist_bundle(site_config, store, bundle)
        if persisted.get("ok") is not True:
            code = persisted.get("error")
            return self._fail(
                code if isinstance(code, str)
                else "evidence_persist_failed",
                persisted.get("status", 503))
        records = bundle.get("records") if isinstance(bundle, dict) \
            else None
        return {"ok": True, "preview_only": True,
                "human_acceptance_required": True,
                "all_passed": result.get("all_passed") is True,
                "record_count": len(records)
                if isinstance(records, list) else 0,
                "stored": True,
                "already_present":
                    persisted.get("already_present") is True,
                "fingerprint": persisted.get("fingerprint"),
                "bytes": persisted.get("bytes")}

    def _counts(self) -> dict[str, Any]:
        callsite = self._callsite.status() if self._callsite else {}
        config = self._resolved_config
        return {
            "booted": callsite.get("booted") is True,
            "route_count": callsite.get("route_count") or 0,
            "evidence_store_configured": self._store is not None,
            "evidence_bundle_configured":
                evidence_status(config).get("configured") is True
                if config is not None else False,
            "rehearsal_configured":
                rehearsal_status(config, self._callsite)
                .get("configured") is True
                if config is not None else False,
        }

    def _fail(self, code: str, status: int = 503) -> dict[str, Any]:
        self._last_error = code
        return _error(code, status)

    def status(self) -> dict[str, Any]:
        """Counts/booleans only; no paths or config values."""
        with self._lock:
            started = self._started
            attempts = self._attempts
            last_error = self._last_error
            counts = self._counts() if started else {
                "booted": False, "route_count": 0,
                "evidence_store_configured": False,
                "evidence_bundle_configured": False,
                "rehearsal_configured": False}
            store_configured = None
            if self._resolved_config is not None:
                store_configured = store_status(
                    self._resolved_config).get("configured") is True
        return {"ok": True, "preview_only": True,
                "human_acceptance_required": True,
                "started": started, "attempts": attempts,
                "last_error": last_error,
                "evidence_store_site_configured": store_configured,
                **counts}
