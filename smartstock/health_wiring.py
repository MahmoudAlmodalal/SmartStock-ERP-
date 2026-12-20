"""Health-endpoint binding for the preview stack (#35).

Scheduler/entrypoint/persistence layers each expose a counts-only
status, but nothing served them: a host health route wired by hand
could leak config values, paths or secrets from a status dict, or
report healthy while a layer was never installed.

* needs its own explicit host config -- ``smartstock_health`` with
  ``enabled`` exactly ``True`` -- on top of every lower layer;
  anything else fails closed with 503;
* GET/HEAD only, non-Guest actor required, query/body never read,
  so a probe cannot influence the result;
* status comes only from host-supplied zero-arg providers (or
  objects exposing ``health_status``/``status``), never a payload;
  provider failures are a generic degraded component, never the
  exception text;
* every component dict is sanitised to a whitelist of
  boolean/integer/short-enum values under non-secret keys --
  paths, config values and secret-shaped keys are dropped;
* overall ``ok`` only when every named component reports ok;
  a missing/failed component is ``degraded`` with HTTP 503;
* ``register`` binds the handler onto a host router exactly once
  (``add_route`` shape), failed registration is not latched and a
  different router is refused; responses carry no-store headers.

Preview-only: read-only status, human acceptance always required.
"""

from __future__ import annotations

import re
import threading
from typing import Any

_CONFIG_KEY = "smartstock_health"
_ROUTE = "/smartstock/preview/health"
_ENDPOINT = "smartstock.preview_health"
_MAX_COMPONENTS = 16
_SAFE_KEY = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_SAFE_VALUE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_SECRET_HINTS = ("secret", "token", "password", "key", "path",
                 "config", "credential", "dsn", "url")


def _enabled(site_config: Any) -> bool:
    if not isinstance(site_config, dict):
        return False
    config = site_config.get(_CONFIG_KEY)
    return isinstance(config, dict) and config.get("enabled") is True


def _sanitise(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    clean: dict[str, Any] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not _SAFE_KEY.match(key):
            continue
        if any(hint in key for hint in _SECRET_HINTS):
            continue
        if isinstance(value, bool) or (
                isinstance(value, int) and not isinstance(value, bool)
                and -10**12 <= value <= 10**12):
            clean[key] = value
        elif isinstance(value, str) and _SAFE_VALUE.match(value):
            clean[key] = value
    return clean


def _component_ok(clean: dict[str, Any]) -> bool:
    if clean.get("ok") is False:
        return False
    if clean.get("installed") is False or clean.get("enabled") is False:
        return False
    if clean.get("status") in ("degraded", "failed", "not_configured",
                               "unavailable"):
        return False
    return clean.get("ok") is True or "installed" in clean \
        or "registered" in clean or "runs" in clean


class HealthBinding:
    """Exactly-once health route + sanitised aggregate status."""

    def __init__(self, site_config: Any, providers: Any = None) -> None:
        self._site_config = site_config
        self._providers = providers if isinstance(providers, dict) else {}
        self._lock = threading.Lock()
        self._registered_with: Any = None
        self._probes = 0
        self._degraded = 0

    def handle(self, method: Any = "GET", actor: Any = None) -> dict[str, Any]:
        headers = {"Cache-Control": "no-store",
                   "Content-Type": "application/json",
                   "X-Content-Type-Options": "nosniff"}
        base = {"preview_only": True, "human_acceptance_required": True,
                "headers": headers}
        if method not in ("GET", "HEAD"):
            return {**base, "ok": False, "error": "method_not_allowed",
                    "status": 405}
        if not isinstance(actor, str) or not actor.strip() \
                or actor.strip().lower() == "guest":
            return {**base, "ok": False, "error": "unauthenticated",
                    "status": 401}
        if not _enabled(self._site_config) or not self._providers \
                or len(self._providers) > _MAX_COMPONENTS:
            return {**base, "ok": False, "error": "health_not_configured",
                    "status": 503}
        components: dict[str, Any] = {}
        all_ok = True
        for name in sorted(self._providers):
            if not isinstance(name, str) or not _SAFE_KEY.match(name):
                all_ok = False
                continue
            provider = self._providers[name]
            try:
                if callable(provider):
                    raw = provider()
                elif callable(getattr(provider, "health_status", None)):
                    raw = provider.health_status()
                elif callable(getattr(provider, "status", None)):
                    raw = provider.status()
                else:
                    raw = None
            except Exception:
                raw = None
            clean = _sanitise(raw)
            if clean is None or not _component_ok(clean):
                all_ok = False
                components[name] = {"ok": False,
                                    "status": "unavailable"}
            else:
                components[name] = {"ok": True, **clean}
        with self._lock:
            self._probes += 1
            if not all_ok:
                self._degraded += 1
            counts = {"probes": self._probes,
                      "degraded_probes": self._degraded}
        body = {} if method == "HEAD" else {"components": components}
        return {**base, "ok": all_ok,
                "status": 200 if all_ok else 503,
                "health": "ok" if all_ok else "degraded",
                **body, **counts}

    def register(self, router: Any) -> dict[str, Any]:
        with self._lock:
            if self._registered_with is not None:
                if router is self._registered_with:
                    return {"ok": True, "preview_only": True,
                            "already_registered": True,
                            "human_acceptance_required": True}
                return {"ok": False, "error": "health_already_registered",
                        "status": 409, "preview_only": True,
                        "human_acceptance_required": True}
            if not _enabled(self._site_config):
                return {"ok": False, "error": "health_not_configured",
                        "status": 503, "preview_only": True,
                        "human_acceptance_required": True}
            add_route = getattr(router, "add_route", None)
            if not callable(add_route):
                return {"ok": False, "error": "router_unavailable",
                        "status": 503, "preview_only": True,
                        "human_acceptance_required": True}
            try:
                add_route(_ROUTE, self.handle, methods=["GET", "HEAD"],
                          endpoint=_ENDPOINT)
            except Exception:
                return {"ok": False,
                        "error": "health_registration_failed",
                        "status": 503, "preview_only": True,
                        "human_acceptance_required": True}
            self._registered_with = router
            return {"ok": True, "preview_only": True,
                    "already_registered": False,
                    "human_acceptance_required": True}
