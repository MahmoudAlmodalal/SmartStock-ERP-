"""Deployed-host boot call-site binding for the preview console (#35).

``host_boot_wiring.boot_preview`` installs the fixed preview routes,
but a deployed host still needs one safe place to call it from: its
startup / app-factory path.  This module is that call site, and it
stays fail-closed:

* the call site itself needs explicit host config --
  ``smartstock_preview_callsite`` with ``enabled`` exactly ``True`` --
  on top of every lower-layer config; a request payload, header or
  environment string can never enable or reconfigure it;
* site config and handlers come only from host-supplied values or
  zero-argument host provider callables, resolved at startup time
  (so a rotated config is read once, at boot, not per request);
  a provider that raises or returns the wrong shape boots nothing
  and leaks no exception text;
* an optional ``expected_environment`` in the call-site config must
  match the boot config's environment exactly, so a staging config
  copied into production (or the reverse) refuses before any route
  is added;
* ``wrap_app_factory`` calls the host factory exactly once, then
  boots exactly once; a second startup attempt on the same call
  site is a no-op report, never a second install, and concurrent
  attempts are serialised;
* boot failure policy is explicit host config: ``on_boot_failure``
  is ``"raise"`` (the default -- a host that asked for the console
  fails startup loudly instead of silently serving without it) or
  ``"serve_without_preview"`` (the app is returned, the failure is
  recorded counts-only); any other value refuses before boot;
* status is counts-only: attempts, booted, route count, last error
  code -- never paths, handlers, config values or secrets.

Preview-only: the call site performs no business writes; handlers
stay behind the preview API guards.
"""

from __future__ import annotations

import threading
from typing import Any

from smartstock.host_boot_wiring import boot_preview, boot_status

_CONFIG_KEY = "smartstock_preview_callsite"
_FAILURE_POLICIES = ("raise", "serve_without_preview")


class PreviewBootError(RuntimeError):
    """Startup refused: the preview console could not boot.

    Carries only the generic error code, never config or handler
    detail, so it is safe to surface in host startup logs.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _error(code: str, status: int = 503) -> dict[str, Any]:
    return {"ok": False, "error": code, "status": status,
            "preview_only": True}


def _callsite_config(site_config: Any) -> dict | None:
    """Validated call-site config, else None (fail closed)."""
    if not isinstance(site_config, dict):
        return None
    config = site_config.get(_CONFIG_KEY)
    if not isinstance(config, dict) or config.get("enabled") is not True:
        return None
    policy = config.get("on_boot_failure", "raise")
    if policy not in _FAILURE_POLICIES:
        return None
    expected = config.get("expected_environment")
    if expected is not None:
        boot = site_config.get("smartstock_preview_boot")
        if not isinstance(boot, dict) or \
                boot.get("environment") != expected:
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


class BootCallSite:
    """One deployed-host startup call site; boots at most once."""

    def __init__(self, site_config: Any, handlers: Any, *,
                 register_shutdown: Any = None) -> None:
        self._site_config = site_config
        self._handlers = handlers
        self._register_shutdown = register_shutdown
        self._lock = threading.Lock()
        self._attempts = 0
        self._booted = False
        self._route_count = 0
        self._last_error: str | None = None
        self._app: Any = None
        self._resolved_config: dict | None = None

    def startup(self, app: Any) -> dict[str, Any]:
        """Boot the preview routes on ``app`` exactly once."""
        with self._lock:
            if self._booted:
                return {"ok": True, "preview_only": True,
                        "already_booted": True,
                        "route_count": self._route_count}
            self._attempts += 1
            site_config = _resolve(self._site_config, dict)
            if site_config is None:
                return self._fail("callsite_config_unavailable")
            config = _callsite_config(site_config)
            if config is None:
                return self._fail("callsite_not_configured")
            handlers = _resolve(self._handlers, dict)
            if handlers is None:
                return self._fail("callsite_handlers_unavailable")
            if self._register_shutdown is not None and \
                    not callable(self._register_shutdown):
                return self._fail("shutdown_hook_invalid", 400)
            result = boot_preview(
                site_config, app, handlers,
                register_shutdown=self._register_shutdown)
            if result.get("ok") is not True:
                code = result.get("error")
                return self._fail(
                    code if isinstance(code, str) else "boot_failed",
                    result.get("status", 503))
            self._booted = True
            self._app = app
            self._resolved_config = site_config
            self._route_count = result.get("route_count") or 0
            self._last_error = None
            return {"ok": True, "preview_only": True,
                    "already_booted": bool(result.get("already_booted")),
                    "route_count": self._route_count,
                    "environment": result.get("environment")}

    def _fail(self, code: str, status: int = 503) -> dict[str, Any]:
        self._last_error = code
        return _error(code, status)

    def failure_policy(self) -> str:
        """The host's explicit policy; ``"raise"`` when unreadable."""
        site_config = _resolve(self._site_config, dict)
        config = _callsite_config(site_config) \
            if site_config is not None else None
        if config is None:
            return "raise"
        return config.get("on_boot_failure", "raise")

    def status(self) -> dict[str, Any]:
        """Counts-only call-site status; no paths or config values."""
        booted = self._booted
        route_count = self._route_count
        if booted and self._app is not None and \
                self._resolved_config is not None:
            live = boot_status(self._resolved_config, self._app)
            booted = live.get("booted") is True
            route_count = live.get("route_count") or 0
        return {"ok": True, "preview_only": True,
                "attempts": self._attempts,
                "booted": booted,
                "route_count": route_count,
                "last_error": self._last_error}


def wrap_app_factory(factory: Any, callsite: Any):
    """Wrap a host app factory: build once, boot once, then serve.

    The factory is called exactly once per invocation of the
    wrapper; the preview boot then runs through ``callsite``.  On
    boot failure the host's explicit policy decides: raise
    :class:`PreviewBootError` (default) or return the app without
    the preview console.
    """
    if not callable(factory):
        raise PreviewBootError("app_factory_invalid")
    if not isinstance(callsite, BootCallSite):
        raise PreviewBootError("callsite_invalid")

    def create_app(*args: Any, **kwargs: Any) -> Any:
        app = factory(*args, **kwargs)
        result = callsite.startup(app)
        if result.get("ok") is not True and \
                callsite.failure_policy() == "raise":
            raise PreviewBootError(result.get("error", "boot_failed"))
        return app

    return create_app
