"""Frontend rendering wiring for the SS preview console (#35).

Pure, preview-only HTML rendering of the ``ui_wiring.console_view``
view model.  It performs no dispatch, no persistence, and no outbound
calls, and emits no script and no inline event handlers, so the host
page can serve it under a strict CSP and wire clicks itself.

Rules enforced here:
- fail-closed: a view that is not a mapping, or does not declare
  ``preview_only is True``, renders only a generic unavailable notice;
- every interpolated value is HTML-escaped; endpoint/capability names
  must match a strict identifier pattern or the row is dropped;
- a row is rendered runnable only when the view model says so --
  anything else (unknown state, forged flags) renders disabled with
  its reason, so the page never offers a call dispatch would refuse;
- identifiers render LTR (``dir="ltr"``) even inside an RTL console;
- the persistence banner shows counts only; result rendering drops
  secret-looking keys, truncates long values, and never echoes nested
  payloads beyond their size.
"""

from __future__ import annotations

import html
import re
from typing import Any, Mapping

_IDENT = re.compile(r"^[a-z][a-z0-9_.\-]{0,79}$")
_LOCALES = frozenset({"en", "ar", "de"})
_DIRS = frozenset({"ltr", "rtl"})
_STATES = frozenset({"runnable", "disabled"})
_REASONS = frozenset({"missing_capability", "not_configured"})
_PERSISTENCE_STATES = frozenset({"disabled", "ready", "unavailable", "unknown"})
_SECRET_KEY = re.compile(
    r"(secret|token|password|passwd|api[_-]?key|authorization|cookie|credential)",
    re.IGNORECASE,
)
_MAX_TEXT = 200
_MAX_ROWS = 64
_MAX_RESULT_ENTRIES = 32

_UNAVAILABLE = {
    "en": "Preview console unavailable.",
    "ar": "وحدة المعاينة غير متاحة.",
    "de": "Vorschau-Konsole nicht verfügbar.",
}


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _text(value: Any, fallback: str = "") -> str:
    if not isinstance(value, str):
        return fallback
    cleaned = value.strip()
    return cleaned[:_MAX_TEXT] if cleaned else fallback


def _count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10**9:
        return value
    return None


def _locale(view: Mapping[str, Any]) -> str:
    loc = view.get("locale")
    return loc if isinstance(loc, str) and loc in _LOCALES else "en"


def _unavailable(locale: str) -> str:
    direction = "rtl" if locale == "ar" else "ltr"
    return (
        f'<section class="ss-preview-console" lang="{locale}" dir="{direction}" '
        f'role="status"><p>{_esc(_UNAVAILABLE[locale])}</p></section>'
    )


def _persistence_banner(view: Mapping[str, Any]) -> str:
    persistence = view.get("persistence")
    if not isinstance(persistence, Mapping):
        return ""
    state = persistence.get("state")
    if not isinstance(state, str) or state not in _PERSISTENCE_STATES:
        state = "unknown"
    label = _text(persistence.get("label"))
    if not label:
        return ""
    counts = []
    for key in ("stored", "expired", "capacity"):
        value = _count(persistence.get(key))
        if value is not None:
            counts.append(f'<span data-count="{key}">{value}</span>')
    suffix = f' {" ".join(counts)}' if counts else ""
    return (
        f'<p class="ss-preview-persistence" data-state="{state}" role="status">'
        f"{_esc(label)}{suffix}</p>"
    )


def _endpoint_row(row: Any) -> str | None:
    if not isinstance(row, Mapping):
        return None
    name = row.get("name")
    capability = row.get("capability")
    if not (isinstance(name, str) and _IDENT.match(name)):
        return None
    if not (isinstance(capability, str) and _IDENT.match(capability)):
        return None
    issue = _count(row.get("issue"))
    state = row.get("state")
    runnable = state == "runnable"
    if not isinstance(state, str) or state not in _STATES:
        runnable = False
    reason = row.get("reason")
    if runnable:
        reason = None
    elif not (isinstance(reason, str) and reason in _REASONS):
        reason = "not_configured"
    reason_label = _text(row.get("reason_label"))
    idempotency_label = (
        _text(row.get("idempotency_label"))
        if row.get("requires_idempotency") is True else ""
    )
    issue_html = f' <span class="ss-preview-issue">#{issue}</span>' if issue else ""
    reason_id = f"ss-reason-{name}"
    described = f' aria-describedby="{_esc(reason_id)}"' if reason_label else ""
    disabled = "" if runnable else " disabled"
    reason_html = (
        f'<span class="ss-preview-reason" id="{_esc(reason_id)}">'
        f"{_esc(reason_label)}</span>" if reason_label else ""
    )
    idem_html = (
        f'<span class="ss-preview-idempotency">{_esc(idempotency_label)}</span>'
        if idempotency_label else ""
    )
    reason_attr = f' data-reason="{reason}"' if reason else ""
    return (
        f'<li class="ss-preview-endpoint" data-state="'
        f'{"runnable" if runnable else "disabled"}"{reason_attr}>'
        f'<button type="button" data-endpoint="{_esc(name)}"{disabled}{described}>'
        f'<bdi dir="ltr">{_esc(name)}</bdi></button>{issue_html}'
        f' <span class="ss-preview-capability" dir="ltr">{_esc(capability)}</span>'
        f"{idem_html}{reason_html}</li>"
    )


def render_console_html(view: Any) -> str:
    """Render the preview console fragment; fail-closed, script-free."""
    if not isinstance(view, Mapping) or view.get("preview_only") is not True:
        locale = _locale(view) if isinstance(view, Mapping) else "en"
        return _unavailable(locale)
    locale = _locale(view)
    direction = view.get("dir")
    if not (isinstance(direction, str) and direction in _DIRS):
        direction = "rtl" if locale == "ar" else "ltr"
    title = _text(view.get("title"), "Preview console")
    notice = _text(view.get("preview_only_label") or view.get("notice"))
    rows_in = view.get("endpoints")
    rows: list[str] = []
    seen: set[str] = set()
    if isinstance(rows_in, (list, tuple)):
        for row in rows_in[:_MAX_ROWS]:
            rendered = _endpoint_row(row)
            name = row.get("name") if isinstance(row, Mapping) else None
            if rendered is None or name in seen:
                continue
            seen.add(name)
            rows.append(rendered)
    notice_html = f'<p class="ss-preview-notice">{_esc(notice)}</p>' if notice else ""
    return (
        f'<section class="ss-preview-console" lang="{locale}" dir="{direction}">'
        f"<h2>{_esc(title)}</h2>{notice_html}{_persistence_banner(view)}"
        f'<ul class="ss-preview-endpoints">{"".join(rows)}</ul></section>'
    )


def render_result_html(result: Any) -> str:
    """Render a dispatch result summary; secrets/nesting never echoed."""
    if not isinstance(result, Mapping):
        return '<div class="ss-preview-result" role="status"></div>'
    ok = result.get("ok") is True
    entries: list[str] = []
    for key in sorted(result, key=str)[:_MAX_RESULT_ENTRIES]:
        if not isinstance(key, str) or _SECRET_KEY.search(key):
            continue
        value = result[key]
        if isinstance(value, bool) or value is None:
            shown = str(value).lower()
        elif isinstance(value, (int, float)):
            shown = str(value)
        elif isinstance(value, str):
            shown = value[:_MAX_TEXT]
        elif isinstance(value, (list, tuple, Mapping)):
            shown = f"[{len(value)}]"
        else:
            continue
        entries.append(
            f'<div class="ss-preview-result-row"><dt dir="ltr">{_esc(key)}</dt>'
            f"<dd>{_esc(shown)}</dd></div>"
        )
    return (
        f'<div class="ss-preview-result" data-ok="{"true" if ok else "false"}" '
        f'role="status"><dl>{"".join(entries)}</dl></div>'
    )
