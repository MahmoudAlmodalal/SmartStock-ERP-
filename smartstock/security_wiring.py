"""SS-18 (#54) security/recovery wiring: strict rows, fail-closed config.

Authored fresh for the wiring slice on top of ``security_recovery``.
Site config keys (all fail-closed):
- ``smartstock_export_grant_users``: users holding the separate export
  grant; unconfigured means nobody may export, never a silent grant.
- ``smartstock_security_admins``: users allowed to approve deletions and
  restore verification; unconfigured means no approver exists.
- ``smartstock_backup_site``: expected site name for backup manifests;
  unconfigured means manifests cannot be verified for this site.

Decisions/previews only: no persistence, session storage, backup I/O or
scheduling here. Rows are parsed strictly (unknown fields refused, booleans
must be real booleans, timestamps must be timezone-aware ISO strings) so a
malformed fresh row denies instead of being guessed at.
"""

import re
from datetime import datetime

from smartstock.approval_policy import ROLE_CAPABILITIES, MembershipState
from smartstock.security_recovery import (
    SessionState,
    authorize_operation,
    deletion_decision,
    evaluate_backup_retention,
    evaluate_latency,
    evaluate_session,
    login_throttle_decision,
    operation_permission,
    permission_matrix,
    redact_sensitive,
    stale_operations,
    unregistered_operations,
    verify_backup_manifest,
    BackupRecord,
)

_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@/-]{0,127}$")


class SecurityError(ValueError):
    """Raised with a stable machine-readable code."""


def _row(row, allowed, required):
    if not isinstance(row, dict):
        raise SecurityError("invalid_row")
    if set(row) - set(allowed):
        raise SecurityError("unknown_row_fields")
    for field in required:
        if field not in row or row[field] is None:
            raise SecurityError(f"missing_{field}")
    return row


def _ident(value, field):
    if not isinstance(value, str) or not _IDENT_RE.match(value):
        raise SecurityError(f"invalid_{field}")
    return value


def _bool(row, field, default):
    value = row.get(field, default)
    if not isinstance(value, bool):
        raise SecurityError(f"invalid_{field}")
    return value


def _time(value, field):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise SecurityError(f"invalid_{field}") from None
    else:
        raise SecurityError(f"invalid_{field}")
    if parsed.tzinfo is None:
        raise SecurityError(f"invalid_{field}")
    return parsed


def _config_users(config, key):
    if not isinstance(config, dict):
        return frozenset()
    value = config.get(key)
    if not isinstance(value, (list, tuple)):
        return frozenset()
    return frozenset(u for u in value if isinstance(u, str) and _IDENT_RE.match(u))


def parse_session_row(row):
    """Fresh session row -> SessionState; malformed rows are refused."""
    _row(row,
         ("user", "site", "issued_at", "last_seen_at", "authenticated_at",
          "revoked", "user_enabled", "password_changed_at", "mfa_verified",
          "cookie_secure", "cookie_http_only", "cookie_host_only",
          "csrf_verified"),
         ("user", "site", "issued_at", "last_seen_at"))
    return SessionState(
        user=_ident(row["user"], "user"),
        site=_ident(row["site"], "site"),
        issued_at=_time(row["issued_at"], "issued_at"),
        last_seen_at=_time(row["last_seen_at"], "last_seen_at"),
        authenticated_at=(_time(row["authenticated_at"], "authenticated_at")
                          if row.get("authenticated_at") is not None else None),
        revoked=_bool(row, "revoked", False),
        user_enabled=_bool(row, "user_enabled", True),
        password_changed_at=(_time(row["password_changed_at"], "password_changed_at")
                             if row.get("password_changed_at") is not None else None),
        mfa_verified=_bool(row, "mfa_verified", False),
        cookie_secure=_bool(row, "cookie_secure", False),
        cookie_http_only=_bool(row, "cookie_http_only", False),
        cookie_host_only=_bool(row, "cookie_host_only", False),
        csrf_verified=_bool(row, "csrf_verified", False),
    )


def parse_membership_row(row):
    """Fresh membership row -> MembershipState; unknown roles refused."""
    _row(row,
         ("user", "company_id", "role", "active", "user_enabled",
          "company_active", "branch_ids", "warehouse_ids", "access_version"),
         ("user", "company_id", "role"))
    if row["role"] not in ROLE_CAPABILITIES:
        raise SecurityError("invalid_role")
    version = row.get("access_version", 0)
    if isinstance(version, bool) or not isinstance(version, int) or version < 0:
        raise SecurityError("invalid_access_version")
    scopes = {}
    for field in ("branch_ids", "warehouse_ids"):
        value = row.get(field, ())
        if not isinstance(value, (list, tuple)):
            raise SecurityError(f"invalid_{field}")
        scopes[field] = frozenset(_ident(v, field) for v in value)
    return MembershipState(
        user=_ident(row["user"], "user"),
        company_id=_ident(row["company_id"], "company_id"),
        role=row["role"],
        active=_bool(row, "active", False),
        user_enabled=_bool(row, "user_enabled", False),
        company_active=_bool(row, "company_active", False),
        branch_ids=scopes["branch_ids"],
        warehouse_ids=scopes["warehouse_ids"],
        access_version=version,
    )


def authorize_request(config, *, operation, method, session_row, membership_row,
                      claimed_row, now, site, user,
                      external_grant_verified=False):
    """Full gate preview for one exposed operation against fresh rows.

    Export grant comes only from config; a malformed fresh row denies with
    its parse code instead of raising into the handler.
    """
    try:
        session = parse_session_row(session_row)
        fresh = parse_membership_row(membership_row) if membership_row else None
        claimed = parse_membership_row(claimed_row) if claimed_row else None
    except SecurityError as exc:
        return {"allowed": False, "reason": str(exc), "operation": operation}
    export_grant = user in _config_users(config, "smartstock_export_grant_users")
    decision = authorize_operation(
        operation, session=session, now=_time(now, "now"), site=site,
        user=user, method=method, claimed=claimed, fresh=fresh,
        export_grant=export_grant,
        external_grant_verified=bool(external_grant_verified),
    )
    op = operation_permission(operation)
    return {
        "allowed": decision.allowed,
        "reason": decision.reason,
        "operation": operation,
        "kind": op.kind if op else None,
        "requires_csrf": op.requires_csrf if op else None,
        "requires_revalidation": op.requires_revalidation if op else None,
        "export_grant": export_grant,
    }


def session_preview(session_row, *, now, site, user, method="GET", sensitive=False):
    try:
        session = parse_session_row(session_row)
    except SecurityError as exc:
        return {"allowed": False, "reason": str(exc)}
    decision = evaluate_session(session, now=_time(now, "now"), site=site,
                                user=user, method=method, sensitive=bool(sensitive))
    return {"allowed": decision.allowed, "reason": decision.reason}


def login_throttle_preview(failure_rows, *, now):
    """Failure timestamps from fresh rows; malformed rows are dropped, but a
    non-list input denies rather than silently allowing."""
    if not isinstance(failure_rows, (list, tuple)):
        return {"allowed": False, "reason": "invalid_failure_rows"}
    times = []
    for row in failure_rows:
        try:
            times.append(_time(row.get("failed_at") if isinstance(row, dict) else row,
                               "failed_at"))
        except SecurityError:
            continue
    decision = login_throttle_decision(times, now=_time(now, "now"))
    return {"allowed": decision.allowed, "reason": decision.reason,
            "failures_in_window": len(times)}


def registry_coverage_preview(exposed_operations):
    """Every exposed operation must be registered; stale entries flagged."""
    if not isinstance(exposed_operations, (list, tuple)):
        raise SecurityError("invalid_exposed_operations")
    exposed = [_ident(name, "operation") for name in exposed_operations]
    unregistered = unregistered_operations(exposed)
    return {
        "covered": not unregistered,
        "unregistered": list(unregistered),
        "stale": list(stale_operations(exposed)),
        "exposed_count": len(set(exposed)),
    }


def permission_matrix_preview(config, *, user):
    """Role matrix; export column only when this user holds the grant."""
    export_grant = user in _config_users(config, "smartstock_export_grant_users")
    matrix = permission_matrix(export_grant=export_grant)
    return {"export_grant": export_grant,
            "roles": {role: list(ops) for role, ops in sorted(matrix.items())}}


def backup_manifest_preview(config, manifest, actual, *, now):
    """Verify a manifest only for the configured site; unconfigured denies."""
    site = config.get("smartstock_backup_site") if isinstance(config, dict) else None
    if not isinstance(site, str) or not _IDENT_RE.match(site):
        return {"ok": False, "gaps": ["backup_site_not_configured"], "checked": []}
    result = verify_backup_manifest(manifest, actual, now=_time(now, "now"),
                                    expected_site=site)
    return {"ok": result.ok, "gaps": list(result.gaps),
            "checked": list(result.checked)}


def backup_retention_preview(record_rows, *, now):
    if not isinstance(record_rows, (list, tuple)):
        raise SecurityError("invalid_backup_rows")
    records = []
    for row in record_rows:
        _row(row, ("backup_id", "created_at", "verified", "legal_hold"),
             ("backup_id", "created_at"))
        records.append(BackupRecord(
            backup_id=_ident(row["backup_id"], "backup_id"),
            created_at=_time(row["created_at"], "created_at"),
            verified=_bool(row, "verified", False),
            legal_hold=_bool(row, "legal_hold", False),
        ))
    decisions = evaluate_backup_retention(records, now=_time(now, "now"))
    return {bid: {"action": action, "reason": reason}
            for bid, (action, reason) in sorted(decisions.items())}


def deletion_preview(config, *, category, created_at, now, approved_by,
                     legal_hold=False, newer_verified_backup=False):
    """Deletion needs a configured security admin as approver, fail-closed."""
    admins = _config_users(config, "smartstock_security_admins")
    if approved_by not in admins:
        return {"allowed": False, "reason": "approver_not_security_admin"}
    decision = deletion_decision(
        category, created_at=_time(created_at, "created_at"),
        now=_time(now, "now"), legal_hold=bool(legal_hold),
        approved_by=approved_by,
        newer_verified_backup=bool(newer_verified_backup),
    )
    return {"allowed": decision.allowed, "reason": decision.reason}


def latency_preview(samples):
    if not isinstance(samples, dict):
        raise SecurityError("invalid_samples")
    return evaluate_latency(samples)


def redacted_log_preview(payload):
    """Log payload with credential-like fields redacted, recursively."""
    return redact_sensitive(payload)
