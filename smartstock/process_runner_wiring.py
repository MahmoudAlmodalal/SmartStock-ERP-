"""Deployed-host process runner for the SmartStock preview stack (#35).

One-call bridge the deployed host's main thread uses at process start:
``ProcessRunner.run(app, handlers)`` starts the merged HostLifecycle,
installs the merged SignalBinding (SIGTERM/SIGINT -> lifecycle.stop()),
then either runs the host's blocking ``serve()`` callable or polls the
signal binding until a termination signal has stopped the lifecycle.
It always uninstalls the signal handlers on the way out and maps every
outcome to a small integer exit code, never leaking exception text,
config values or paths.

Fail-closed by construction:
- ``smartstock_process_runner`` site config must be a mapping with
  ``enabled`` exactly True; unknown keys are refused.
- ``require_main_thread`` defaults to True (real signal registration
  only works there) and must be an exact bool when configured.
- ``poll_interval_seconds`` (0.1..5) and ``max_wait_seconds``
  (0..86400, 0 = wait indefinitely) are bounded numbers; bools refused.
- Order is start -> signal-install -> serve/wait -> uninstall. A failed
  lifecycle start installs nothing; a failed signal install rolls back
  by stopping the lifecycle; a serve() failure still stops/uninstalls.
- run() is exactly-once per runner; a second call is refused (409).
- status() returns counts/state only; human acceptance stays required.

This module registers nothing and starts nothing at import time.
Real process supervision, restart policy and human acceptance remain
with the deployed host and issue #35.
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable, Mapping, Optional

_CONFIG_KEYS = {"enabled", "require_main_thread", "poll_interval_seconds", "max_wait_seconds"}


class ProcessRunnerError(RuntimeError):
    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _resolve_config(provider: Callable[[], Any]) -> dict:
    try:
        config = provider()
    except Exception:
        raise ProcessRunnerError("process_runner_config_unavailable", 503) from None
    if not isinstance(config, Mapping):
        raise ProcessRunnerError("process_runner_not_configured", 503)
    section = config.get("smartstock_process_runner")
    if not isinstance(section, Mapping) or section.get("enabled") is not True:
        raise ProcessRunnerError("process_runner_not_configured", 503)
    if set(section) - _CONFIG_KEYS:
        raise ProcessRunnerError("process_runner_config_invalid", 400)
    require_main = section.get("require_main_thread", True)
    poll = section.get("poll_interval_seconds", 0.5)
    max_wait = section.get("max_wait_seconds", 0)
    if not isinstance(require_main, bool):
        raise ProcessRunnerError("process_runner_config_invalid", 400)
    if not _number(poll) or not 0.1 <= poll <= 5:
        raise ProcessRunnerError("process_runner_config_invalid", 400)
    if not _number(max_wait) or not 0 <= max_wait <= 86400:
        raise ProcessRunnerError("process_runner_config_invalid", 400)
    return {"require_main_thread": require_main, "poll": float(poll), "max_wait": float(max_wait)}


def _failed(result: Any) -> bool:
    return isinstance(result, Mapping) and (result.get("ok") is False or "error" in result)


class ProcessRunner:
    """Start lifecycle + signals, serve or wait, clean up, exit code out."""

    def __init__(self, config_provider, lifecycle, signal_binding,
                 sleeper: Optional[Callable[[float], None]] = None,
                 is_main_thread: Optional[Callable[[], bool]] = None) -> None:
        if not callable(config_provider):
            raise ProcessRunnerError("process_runner_config_unavailable", 503)
        if lifecycle is None or not callable(getattr(lifecycle, "start", None)) \
                or not callable(getattr(lifecycle, "stop", None)):
            raise ProcessRunnerError("process_runner_lifecycle_invalid", 400)
        if signal_binding is None or not callable(getattr(signal_binding, "install", None)) \
                or not callable(getattr(signal_binding, "uninstall", None)):
            raise ProcessRunnerError("process_runner_signal_invalid", 400)
        self._provider = config_provider
        self._lifecycle = lifecycle
        self._signals = signal_binding
        self._sleep = sleeper if sleeper is not None else time.sleep
        self._is_main = is_main_thread or (lambda: threading.current_thread() is threading.main_thread())
        self._lock = threading.Lock()
        self._state = "not_run"  # running | finished
        self._counts = {"runs": 0, "starts": 0, "start_failures": 0,
                        "signal_installs": 0, "signal_failures": 0,
                        "serve_failures": 0, "waits_timed_out": 0,
                        "rollbacks": 0, "uninstalls": 0, "exit_code": None}

    def run(self, app: Any, handlers: Any, serve: Optional[Callable[[], Any]] = None) -> int:
        with self._lock:
            if self._state != "not_run":
                raise ProcessRunnerError("process_runner_already_run", 409)
            self._state = "running"
            self._counts["runs"] += 1
        try:
            cfg = _resolve_config(self._provider)
            if cfg["require_main_thread"] and not self._is_main():
                return self._finish(1)
            # Config is host-owned: lifecycle receives the same resolved mapping.
            try:
                config = self._provider()
            except Exception:
                return self._finish(1)
            try:
                result = self._lifecycle.start(app, config, handlers)
            except Exception:
                result = None
                self._counts["start_failures"] += 1
                return self._finish(1)
            if _failed(result):
                self._counts["start_failures"] += 1
                return self._finish(1)
            self._counts["starts"] += 1
            try:
                self._signals.install()
            except Exception:
                self._counts["signal_failures"] += 1
                self._counts["rollbacks"] += 1
                try:
                    self._lifecycle.stop()
                except Exception:
                    pass
                return self._finish(1)
            self._counts["signal_installs"] += 1
            code = self._serve_or_wait(cfg, serve)
            # Normal serve return / wait timeout: stop lifecycle ourselves.
            # If a signal already stopped it, stop() is exactly-once downstream.
            try:
                self._lifecycle.stop()
            except Exception:
                code = 1
            try:
                self._signals.uninstall()
                self._counts["uninstalls"] += 1
            except Exception:
                code = 1
            return self._finish(code)
        except ProcessRunnerError:
            self._finish(1)
            raise

    def _serve_or_wait(self, cfg: dict, serve) -> int:
        if serve is not None:
            try:
                result = serve()
            except Exception:
                self._counts["serve_failures"] += 1
                return 1
            if isinstance(result, bool):
                return 0 if result else 1
            if isinstance(result, int) and 0 <= result <= 255:
                return result
            return 0 if result is None else 1
        waited = 0.0
        while True:
            state = None
            status = getattr(self._signals, "status", None)
            if callable(status):
                try:
                    state = status().get("state")
                except Exception:
                    state = None
            if state == "stopped":
                return 0
            if cfg["max_wait"] and waited >= cfg["max_wait"]:
                self._counts["waits_timed_out"] += 1
                return 1
            self._sleep(cfg["poll"])
            waited += cfg["poll"]

    def _finish(self, code: int) -> int:
        with self._lock:
            self._state = "finished"
            self._counts["exit_code"] = code
        return code

    def status(self) -> dict:
        with self._lock:
            return {"state": self._state, "counts": dict(self._counts),
                    "human_acceptance_required": True}
