"""Deployed-host main() entrypoint for the SmartStock preview stack (#35).

The last one-call bridge the deployed host's ``__main__`` uses:
``HostMain.main(argv)`` strictly parses a tiny fixed argv surface,
loads the host-owned site config through a host-supplied loader,
builds the app/handlers/runner through host-supplied factories and
delegates to the merged ProcessRunner. ``--check`` validates config
and factories without starting anything; ``--run`` runs exactly once.

Fail-closed by construction:
- ``smartstock_host_main`` site config must be a mapping with
  ``enabled`` exactly True; unknown keys are refused.
- argv must be a list/tuple of strings, at most 2 items, drawn only
  from {"--check", "--run"}; exactly one mode is required, duplicates
  and unknown flags are refused. No config values, paths or secrets
  are ever accepted from argv.
- Config, app, handlers and runner come only from host-supplied
  callables; a loader/factory failure is generic (no exception text,
  config values or paths leak).
- The runner result must be an int exit code 0..255 (bools refused);
  anything else maps to 1.
- main() is exactly-once per instance for --run; --check may repeat
  but never starts the runner. status() is counts/state only;
  human acceptance stays required.

This module registers nothing and starts nothing at import time.
Calling it from the actual deployed host, real rehearsals and human
acceptance remain with the deployed host and issue #35.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Mapping, Optional, Sequence

_CONFIG_KEYS = {"enabled", "allow_check"}
_MODES = {"--check", "--run"}


class HostMainError(RuntimeError):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _parse_argv(argv: Any) -> str:
    if isinstance(argv, (str, bytes)) or not isinstance(argv, (list, tuple)):
        raise HostMainError("host_main_argv_invalid", 400)
    if len(argv) != 1 or not isinstance(argv[0], str) or argv[0] not in _MODES:
        raise HostMainError("host_main_argv_invalid", 400)
    return argv[0]


def _resolve_config(config: Any) -> dict:
    if not isinstance(config, Mapping):
        raise HostMainError("host_main_not_configured", 503)
    section = config.get("smartstock_host_main")
    if not isinstance(section, Mapping) or section.get("enabled") is not True:
        raise HostMainError("host_main_not_configured", 503)
    if set(section) - _CONFIG_KEYS:
        raise HostMainError("host_main_config_invalid", 400)
    allow_check = section.get("allow_check", True)
    if not isinstance(allow_check, bool):
        raise HostMainError("host_main_config_invalid", 400)
    return {"allow_check": allow_check}


class HostMain:
    """Strict argv -> host factories -> ProcessRunner, exit code out."""

    def __init__(self, config_loader, app_factory, handlers_factory,
                 runner_factory, serve: Optional[Callable[[], Any]] = None) -> None:
        for name, fn in (("config", config_loader), ("app", app_factory),
                         ("handlers", handlers_factory), ("runner", runner_factory)):
            if not callable(fn):
                raise HostMainError(f"host_main_{name}_invalid", 400)
        if serve is not None and not callable(serve):
            raise HostMainError("host_main_serve_invalid", 400)
        self._load_config = config_loader
        self._make_app = app_factory
        self._make_handlers = handlers_factory
        self._make_runner = runner_factory
        self._serve = serve
        self._lock = threading.Lock()
        self._state = "not_run"  # checked | running | finished
        self._counts = {"checks": 0, "runs": 0, "argv_refused": 0,
                        "config_failures": 0, "factory_failures": 0,
                        "runner_failures": 0, "exit_code": None}

    def _build(self):
        """Load config + build app/handlers/runner; generic failures."""
        try:
            config = self._load_config()
        except Exception:
            self._counts["config_failures"] += 1
            raise HostMainError("host_main_config_unavailable", 503) from None
        cfg = _resolve_config(config)
        try:
            app = self._make_app()
            handlers = self._make_handlers()
            runner = self._make_runner()
        except Exception:
            self._counts["factory_failures"] += 1
            raise HostMainError("host_main_factory_failed", 503) from None
        if app is None or handlers is None or runner is None \
                or not callable(getattr(runner, "run", None)):
            self._counts["factory_failures"] += 1
            raise HostMainError("host_main_factory_failed", 503)
        return cfg, app, handlers, runner

    def main(self, argv: Sequence[str]) -> int:
        try:
            mode = _parse_argv(argv)
        except HostMainError:
            with self._lock:
                self._counts["argv_refused"] += 1
            raise
        if mode == "--check":
            cfg, _app, _handlers, _runner = self._build()
            if not cfg["allow_check"]:
                raise HostMainError("host_main_check_disabled", 403)
            with self._lock:
                self._counts["checks"] += 1
                if self._state == "not_run":
                    self._state = "checked"
            return 0
        with self._lock:
            if self._state in ("running", "finished"):
                raise HostMainError("host_main_already_run", 409)
            self._state = "running"
            self._counts["runs"] += 1
        try:
            _cfg, app, handlers, runner = self._build()
        except HostMainError:
            self._finish(1)
            raise
        try:
            if self._serve is not None:
                code = runner.run(app, handlers, serve=self._serve)
            else:
                code = runner.run(app, handlers)
        except Exception:
            self._counts["runner_failures"] += 1
            return self._finish(1)
        if isinstance(code, bool) or not isinstance(code, int) or not 0 <= code <= 255:
            self._counts["runner_failures"] += 1
            return self._finish(1)
        return self._finish(code)

    def _finish(self, code: int) -> int:
        with self._lock:
            self._state = "finished"
            self._counts["exit_code"] = code
        return code

    def status(self) -> dict:
        with self._lock:
            return {"state": self._state, "counts": dict(self._counts),
                    "human_acceptance_required": True}
