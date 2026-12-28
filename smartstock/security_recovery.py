"""SS-18 core policy: security, performance budgets and recovery.

Pure, fail-closed rules with no Frappe dependency, following
``approval_policy``: callers own persistence and I/O, this module only
decides. It provides

* a permission-matrix registry covering every operation exposed by
  ``smartstock.api.v1`` (a new whitelisted method without a registry entry
  is a test failure, not a silent grant),
* session and revocation checks (site/user binding, cookie flags, idle and
  absolute expiry, CSRF on writes, step-up for sensitive operations, and
  revalidation against freshly read membership state),
* backup manifest construction and checksum verification,
* a restore verification checklist mirroring ``runtime/verify-restore``,
* backup/data retention and deletion decisions, and
* the performance budget table (shared with ``pilot_performance``) with a
  latency evaluator.

Wiring these decisions into every handler, scheduling off-host backups and
proving them on a deployed site remain separate work; nothing here grants
access by itself.
"""

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from smartstock.approval_policy import (
    ROLE_CAPABILITIES,
    Decision,
    MembershipState,
    capabilities_for,
    revalidate_access,
)
from smartstock.pilot_performance import BUDGET_MS, MIN_SAMPLES

# --------------------------------------------------------------------------
# Permission matrix registry for exposed operations
# --------------------------------------------------------------------------

AUDIENCES = ("company_member", "authenticated_user", "portal_customer", "invitation_token")
OPERATION_KINDS = ("read", "write", "export")
# Capabilities named by the registry: every role capability plus the export
# grant, which the permission matrix keeps separate from read access.
EXPORT_CAPABILITY = "export_data"
KNOWN_CAPABILITIES = frozenset(
    {cap for caps in ROLE_CAPABILITIES.values() for cap in caps} | {EXPORT_CAPABILITY}
)


@dataclass(frozen=True)
class OperationPermission:
    """Intended grant for one exposed operation.

    ``capabilities`` is any-of for company members; empty means any usable
    member (or, for other audiences, the audience grant itself).
    ``requires_export_grant`` is additional: exports and downloads need the
    separate export grant even when the capability matches.
    """

    name: str
    methods: tuple
    audience: str
    kind: str
    capabilities: tuple = ()
    sensitive: bool = False
    requires_export_grant: bool = False

    @property
    def requires_revalidation(self) -> bool:
        """Writes, exports and sensitive reads recheck fresh membership."""
        return self.kind in ("write", "export") or self.sensitive

    @property
    def requires_csrf(self) -> bool:
        return "POST" in self.methods


# ((methods, audience, kind, capabilities, sensitive, export_grant), names)
_OPERATION_GROUPS = (
    ((('GET',), 'company_member', 'read', ('manage_invoices',), True, False), ('pos_variances',)),
    ((('POST',), 'company_member', 'write', ('manage_invoices',), True, False), ('resolve_pos_variance',)),
    ((('GET',), 'company_member', 'export', ('manage_memberships', 'manage_non_owner_memberships'), True, True),
     ('stock_report_document',)),
    ((('GET',), 'company_member', 'read', ('manage_invoices', 'record_payments'), True, False),
     ('pos_registers', 'pos_shift', 'pos_basket', 'pos_result')),
    ((('POST',), 'company_member', 'write', ('manage_invoices', 'record_payments'), True, False),
     ('open_pos_shift', 'record_pos_movement', 'complete_checkout', 'close_pos_shift')),
    ((('GET',), 'company_member', 'read', ('dispatch_orders', 'manage_orders'), True, False),
     ('list_transfer_options', 'list_transfers', 'transfer_result')),
    ((('POST',), 'company_member', 'write', ('dispatch_orders', 'manage_orders'), True, False),
     ('request_transfer', 'advance_transfer')),
    ((('POST',), 'company_member', 'write', ('receive_stock',), True, False), ('confirm_putaway',)),
    ((('GET',), 'company_member', 'read', ('manage_orders',), True, False), ('dispatch_result', 'order_fulfillment_rehearsal')),
    ((('GET',), 'company_member', 'read', ('manage_invoices',), True, False), (
        'customer_receivables_rehearsal_options', 'customer_receivables_rehearsal',
        'supplier_payables_rehearsal_options', 'supplier_payables_rehearsal',
        'order_profitability_rehearsal', 'review_partial_supplier_bills',
    )),
    ((('POST',), 'company_member', 'read', ('manage_invoices',), True, False), ('preview_partial_supplier_bill',)),
    ((('GET',), 'company_member', 'read', ('receive_stock',), True, False), (
        'putaway_sources', 'preview_putaway', 'putaway_result',
        'putaway_fixture_source_choices', 'putaway_fixture_quantity_preview', 'tracked_receiving_counts_fixture',
    )),
    ((('GET',), 'company_member', 'read', (), True, False), ('list_eligible_approvers',)),
    ((('POST',), 'company_member', 'read', (), True, False), ('check_approval',)),
    ((('GET',), 'authenticated_user', 'read', (), False, False), ('context',)),
    ((('GET',), 'company_member', 'read', (), False, False), ('workspace_preference', 'backlog_history', 'inbox')),
    ((('POST',), 'company_member', 'write', (), False, False), ('set_dashboard_view', 'save_workspace')),
    ((('GET',), 'company_member', 'read', ('configure_pc', 'assemble_pc', 'manage_orders'), False, False), ('manufacturing_overview', 'manufacturing_boms', 'build_completion_options', 'latest_assembly_inspection', 'pc_workspace')),
    ((('POST',), 'company_member', 'write', ('configure_pc', 'assemble_pc', 'manage_orders'), False, False), ('release_build', 'schedule_build', 'fail_build_component', 'replace_build_component', 'complete_build', 'record_assembly_inspection', 'cancel_build', 'confirm_build_return', 'assemble_order', 'create_pc_order')),
    ((('GET',), 'company_member', 'export', ('dispatch_orders', 'manage_orders'), False, True), ('print_delivery_note',)),
    ((('GET',), 'company_member', 'read', ('dispatch_orders', 'manage_orders'), False, False), ('shipment_options', 'carrier_label', 'delivery_lines')),
    ((('POST',), 'company_member', 'write', ('dispatch_orders', 'manage_orders'), False, False), ('dispatch_order', 'quote_carrier_label', 'reconcile_carrier_label', 'confirm_return', 'return_shipment', 'inspect_return', 'change_delivery_line')),
    ((('POST',), 'company_member', 'write', ('dispatch_orders', 'manage_orders'), True, False), ('purchase_carrier_label',)),
    ((('GET',), 'company_member', 'read', ('dispatch_orders', 'manage_orders', 'view_stock'), False, False), ('returnable_items', 'return_history')),
    ((('POST',), 'company_member', 'write', ('manage_catalog',), False, False), ('create_product', 'update_product')),
    ((('POST',), 'company_member', 'write', ('manage_catalog', 'manage_orders'), False, False), ('validate_catalog_import',)),
    ((('GET',), 'company_member', 'read', ('manage_company_profile',), False, False), ('get_company_profile',)),
    ((('POST',), 'company_member', 'write', ('manage_company_profile',), False, False), ('update_company_profile', 'set_notifications', 'set_order_limit')),
    ((('POST',), 'company_member', 'write', ('manage_company_profile', 'manage_memberships', 'manage_non_owner_memberships'), False, False), ('receiving_supervisors',)),
    ((('GET',), 'company_member', 'export', ('manage_invoices',), False, True), ('download_accounting_batch', 'download_datev_batch', 'print_invoice')),
    ((('GET',), 'company_member', 'read', ('manage_invoices',), False, False), ('get_accounting_settings', 'list_accounting_batches', 'get_invoice', 'list_datev_batches')),
    ((('POST',), 'company_member', 'write', ('manage_invoices',), False, False), ('save_accounting_settings', 'preview_accounting_batch', 'create_accounting_batch', 'create_datev_batch')),
    ((('POST',), 'company_member', 'write', ('manage_invoices',), True, False), ('decide_accounting_batch', 'issue_invoice', 'decide_datev_batch', 'retry_transfer')),
    ((('POST',), 'company_member', 'write', ('manage_invoices', 'manage_purchasing'), False, False), ('record_supplier_invoice',)),
    ((('GET',), 'company_member', 'read', ('manage_invoices', 'view_catalog'), False, False), ('supplier_invoice_lot_evidence',)),
    ((('POST',), 'company_member', 'write', ('manage_locations',), False, False), ('create_warehouse', 'create_location', 'update_location')),
    ((('GET',), 'company_member', 'read', ('manage_memberships', 'manage_non_owner_memberships'), False, False), ('list_members', 'list_invitations')),
    ((('POST',), 'company_member', 'write', ('manage_memberships', 'manage_non_owner_memberships'), True, False), ('update_member', 'create_invitation', 'revoke_invitation')),
    ((('GET',), 'company_member', 'export', ('manage_orders',), False, True), ('print_repair_invoice',)),
    ((('GET',), 'company_member', 'read', ('manage_orders',), False, False), ('portal_staff_access', 'portal_staff_returns', 'list_repairs', 'repair_detail', 'repair_intake_result', 'repair_replacement_candidates', 'list_orders', 'list_import_reviews')),
    ((('POST',), 'company_member', 'write', ('manage_orders',), True, False), ('set_portal_access',)),
    ((('POST',), 'company_member', 'write', ('manage_orders',), False, False), ('decide_portal_return', 'receive_repair', 'update_repair', 'record_repair_approval', 'record_repair_labor', 'record_repair_component_check', 'record_repair_installation', 'record_repair_replacement', 'issue_repair_part', 'issue_repair_invoice', 'import_orders', 'resolve_import_review', 'confirm_order', 'cancel_order')),
    ((('GET',), 'company_member', 'export', ('manage_orders', 'manage_invoices', 'record_payments'), False, True), ('print_sales_quote',)),
    ((('GET',), 'company_member', 'read', ('manage_orders', 'manage_invoices', 'record_payments'), False, False), ('search_sales_customers', 'search_order_products', 'get_currency_rate', 'list_sales', 'get_sales_price_list', 'get_sales_quote')),
    ((('POST',), 'company_member', 'write', ('manage_orders', 'manage_invoices', 'record_payments'), False, False), ('create_direct_order', 'create_sales_customer', 'save_sales_price_list', 'create_sales_quote', 'convert_sales_quote')),
    ((('POST',), 'company_member', 'write', ('manage_orders', 'manage_invoices', 'record_payments'), True, False), ('record_customer_payment',)),
    ((('POST',), 'company_member', 'write', ('manage_owner_assignments',), True, False), ('transfer_ownership',)),
    ((('POST',), 'company_member', 'write', ('manage_purchasing', 'manage_catalog', 'manage_invoices'), False, False), ('set_reorder_rule', 'create_reorder_draft', 'add_supplier', 'create_supplier_order', 'receive_supplier_order', 'reverse_supplier_order', 'preview_supplier_bill', 'propose_supplier_price', 'advance_supplier_rma')),
    ((('POST',), 'company_member', 'write', ('manage_purchasing', 'manage_catalog', 'manage_invoices'), True, False), ('record_supplier_payment',)),
    ((('GET',), 'company_member', 'read', ('manage_stock_counts',), False, False), ('preview_blind_count_scope', 'blind_count_status', 'find_blind_recount', 'blind_recount_status', 'find_blind_count_review', 'preview_blind_count_review', 'list_counts')),
    ((('POST',), 'company_member', 'write', ('manage_stock_counts',), False, False), ('start_blind_count', 'resume_blind_count', 'save_first_blind_count', 'save_blind_recount', 'count_stock')),
    ((('GET',), 'company_member', 'export', ('pick_orders', 'manage_orders'), False, True), ('print_pick_list', 'print_build_pick_list')),
    ((('GET',), 'company_member', 'read', ('pick_orders', 'manage_orders'), False, False), ('assigned_pick_list', 'assigned_pick_by_reference', 'assigned_pick_preview', 'get_pick_list')),
    ((('POST',), 'company_member', 'write', ('pick_orders', 'manage_orders'), False, False), ('issue_assigned_pick_reference', 'confirm_pick', 'pick_build')),
    ((('GET',), 'company_member', 'read', ('receive_stock', 'manage_catalog'), False, False), ('receipt_result', 'daily_receipts', 'receipt_terms')),
    ((('POST',), 'company_member', 'write', ('receive_stock', 'manage_catalog'), False, False), ('post_receipt', 'receiving_draft_key')),
    ((('GET',), 'company_member', 'read', ('review_supplier_price_proposals',), False, False), ('review_supplier_price_proposal',)),
    ((('POST',), 'company_member', 'write', ('review_supplier_price_proposals', 'approve_operations'), True, False), ('approve_supplier_price_proposal',)),
    ((('GET',), 'company_member', 'read', ('view_audit_history',), False, False), ('operations_audit',)),
    ((('GET',), 'company_member', 'read', ('view_catalog',), False, False), ('list_products', 'get_product', 'find_product_by_barcode')),
    ((('POST',), 'company_member', 'export', ('view_catalog',), False, True), ('export_products',)),
    ((('GET',), 'company_member', 'read', ('view_catalog', 'manage_purchasing'), False, False), ('list_suppliers', 'reorder_rules', 'list_supplier_orders', 'list_supplier_receipts', 'supplier_outstanding_price')),
    ((('GET',), 'company_member', 'read', ('view_catalog', 'view_stock'), False, False), ('list_locations', 'list_warehouses', 'list_company_locations', 'return_locations')),
    ((('GET',), 'company_member', 'export', ('view_stock',), False, True), ('stock_ageing_csv', 'stock_report_csv')),
    ((('GET',), 'company_member', 'read', ('view_stock', 'manage_catalog', 'manage_memberships', 'manage_non_owner_memberships'), False, False), ('operations_summary',)),
    ((('GET',), 'company_member', 'read', ('view_stock', 'view_catalog'), False, False), ('list_balances', 'list_shelf_contents', 'list_movements', 'trace_inventory', 'lookup_serial')),
    ((('POST',), 'invitation_token', 'write', (), True, False), ('accept_invitation',)),
    ((('GET',), 'portal_customer', 'export', (), False, False), ('portal_document', 'portal_repair_invoice')),
    ((('GET',), 'portal_customer', 'read', (), False, False), ('portal_accounts', 'portal_orders', 'portal_warranties', 'portal_repairs')),
    ((('POST',), 'portal_customer', 'write', (), True, False), ('request_portal_return',)),
)


def _build_registry():
    registry = {}
    for (methods, audience, kind, capabilities, sensitive, export), names in _OPERATION_GROUPS:
        for name in names:
            if name in registry:  # pragma: no cover - pinned by unit tests
                raise ValueError(f"duplicate operation in registry: {name}")
            registry[name] = OperationPermission(
                name=name, methods=methods, audience=audience, kind=kind,
                capabilities=capabilities, sensitive=sensitive,
                requires_export_grant=export,
            )
    return registry


OPERATION_PERMISSIONS = _build_registry()


def operation_permission(name):
    """The registry entry for ``name``, or None (callers must deny)."""
    return OPERATION_PERMISSIONS.get(name) if isinstance(name, str) else None


def unregistered_operations(exposed):
    """Exposed names with no registry entry, sorted; empty means covered."""
    return tuple(sorted(set(exposed or ()) - set(OPERATION_PERMISSIONS)))


def stale_operations(exposed):
    """Registry names that are no longer exposed, sorted."""
    return tuple(sorted(set(OPERATION_PERMISSIONS) - set(exposed or ())))


def operations_for_role(role, *, export_grant=False):
    """Company operations a role may perform under the matrix."""
    caps = set(capabilities_for(role))
    if not caps:
        return ()
    allowed = []
    for op in OPERATION_PERMISSIONS.values():
        if op.audience != "company_member":
            continue
        if op.capabilities and not caps.intersection(op.capabilities):
            continue
        if op.requires_export_grant and not export_grant:
            continue
        allowed.append(op.name)
    return tuple(sorted(allowed))


def permission_matrix(*, export_grant=False):
    """Role -> allowed company operations, derived from the registry."""
    return {role: operations_for_role(role, export_grant=export_grant)
            for role in ROLE_CAPABILITIES}


# --------------------------------------------------------------------------
# Sessions and revocation
# --------------------------------------------------------------------------

SESSION_IDLE_TIMEOUT = timedelta(hours=12)
SESSION_ABSOLUTE_TIMEOUT = timedelta(days=7)
# Sensitive operations need authentication this recent, or MFA on the session.
STEP_UP_WINDOW = timedelta(minutes=15)
LOGIN_FAILURE_LIMIT = 5
LOGIN_FAILURE_WINDOW = timedelta(minutes=15)
LOGIN_LOCKOUT = timedelta(minutes=15)


@dataclass(frozen=True)
class SessionState:
    """A freshly read session row; never trust client-supplied claims."""

    user: str
    site: str
    issued_at: datetime
    last_seen_at: datetime
    authenticated_at: datetime | None = None  # defaults to issued_at
    revoked: bool = False
    user_enabled: bool = True
    password_changed_at: datetime | None = None
    mfa_verified: bool = False
    cookie_secure: bool = True
    cookie_http_only: bool = True
    cookie_host_only: bool = True
    csrf_verified: bool = False


def _aware(value):
    return isinstance(value, datetime) and value.tzinfo is not None


def evaluate_session(session, *, now, site, user, method="GET", sensitive=False):
    """Decide whether a session may act, fail-closed on every mismatch."""
    if not isinstance(session, SessionState) or not _aware(now):
        return Decision(False, "session_missing")
    if not session.user or session.user == "Guest" or session.user != user:
        return Decision(False, "session_user_mismatch")
    if not site or session.site != site:
        return Decision(False, "session_site_mismatch")
    if session.revoked or not session.user_enabled:
        return Decision(False, "session_revoked")
    if not (session.cookie_secure and session.cookie_http_only and session.cookie_host_only):
        return Decision(False, "session_cookie_insecure")
    issued, seen = session.issued_at, session.last_seen_at
    if not _aware(issued) or not _aware(seen) or issued > now or seen > now or seen < issued:
        return Decision(False, "session_invalid_timestamps")
    if session.password_changed_at is not None and (
        not _aware(session.password_changed_at) or session.password_changed_at > issued
    ):
        # A password change revokes sessions issued before it.
        return Decision(False, "session_revoked")
    if now - issued > SESSION_ABSOLUTE_TIMEOUT:
        return Decision(False, "session_expired_absolute")
    if now - seen > SESSION_IDLE_TIMEOUT:
        return Decision(False, "session_expired_idle")
    if str(method).upper() == "POST" and not session.csrf_verified:
        return Decision(False, "csrf_required")
    if sensitive and not session.mfa_verified:
        authenticated = session.authenticated_at or issued
        if not _aware(authenticated) or now - authenticated > STEP_UP_WINDOW:
            return Decision(False, "step_up_required")
    return Decision(True, "session_current")


def login_throttle_decision(failure_times, *, now):
    """Lock sign-in after repeated failures inside the window.

    ``failure_times`` are freshly read attempt timestamps for one account
    (callers also throttle by source). Returns the lockout end when locked.
    """
    if not _aware(now):
        return Decision(False, "invalid_time")
    recent = sorted(
        t for t in failure_times or ()
        if _aware(t) and now - LOGIN_FAILURE_WINDOW < t <= now
    )
    if len(recent) >= LOGIN_FAILURE_LIMIT:
        unlock = recent[-LOGIN_FAILURE_LIMIT] + LOGIN_FAILURE_WINDOW + LOGIN_LOCKOUT
        if now < unlock:
            return Decision(False, "login_throttled")
    return Decision(True, "login_allowed")


def authorize_operation(name, *, session, now, site, user, method,
                        claimed=None, fresh=None, export_grant=False,
                        external_grant_verified=False):
    """Full gate for one exposed operation against fresh state.

    Company operations revalidate the session's claimed membership against
    the freshly read row, so revocation, role and scope changes deny the
    next write/download immediately. Portal and invitation operations need
    their own grant (customer account / single-use token) verified by the
    caller; this gate never substitutes company membership for it.
    """
    op = operation_permission(name)
    if op is None:
        return Decision(False, "operation_not_registered")
    if str(method).upper() not in op.methods:
        return Decision(False, "method_not_allowed")
    session_decision = evaluate_session(
        session, now=now, site=site, user=user, method=method,
        sensitive=op.sensitive,
    )
    if not session_decision.allowed:
        return session_decision
    if op.audience in ("portal_customer", "invitation_token"):
        if not external_grant_verified:
            return Decision(False, "external_grant_required")
        return Decision(True, "authorized")
    if op.audience == "authenticated_user":
        return Decision(True, "authorized")
    # Company member: fresh membership is mandatory, claimed state (when the
    # session carries one) must still match it exactly.
    if not isinstance(fresh, MembershipState) or not fresh.usable:
        return Decision(False, "access_revoked")
    if fresh.user != user:
        return Decision(False, "access_scope_changed")
    if claimed is not None:
        revalidated = revalidate_access(claimed, fresh)
        if not revalidated.allowed:
            return revalidated
    if op.capabilities and not set(op.capabilities).intersection(fresh.capabilities):
        return Decision(False, "capability_not_granted")
    if op.requires_export_grant and not export_grant:
        return Decision(False, "export_grant_required")
    return Decision(True, "authorized")


# --------------------------------------------------------------------------
# Backup manifest and checksum verification
# --------------------------------------------------------------------------

BACKUP_SCHEMA_VERSION = 1
REQUIRED_BACKUP_COMPONENTS = ("database", "public_files", "private_files", "site_config")
# Recovery targets (policy, not evidence): a verified backup at most this
# old, and a restore verified within this long.
BACKUP_RPO = timedelta(minutes=15)
RESTORE_RTO = timedelta(hours=2)
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_ARTIFACT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\Z")
_SECRET_KEY = re.compile(
    r"password|secret|token|api[_-]?key|private[_-]?key|encryption[_-]?key|credential|cookie|authorization",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class VerificationResult:
    ok: bool
    gaps: tuple = ()
    checked: tuple = ()


def sha256_bytes(content):
    return hashlib.sha256(content).hexdigest()


def build_backup_manifest(*, site, created_at, artifacts, app_version,
                          encryption_key_present, off_host=True, encrypted=True):
    """Build a manifest from ``(component, name, content_bytes)`` artifacts.

    The manifest records that an encryption key exists, never its value.
    """
    if not _aware(created_at):
        raise ValueError("created_at must be timezone-aware")
    rows = []
    for component, name, content in artifacts or ():
        if not isinstance(content, (bytes, bytearray)):
            raise ValueError("artifact content must be bytes")
        rows.append({
            "component": component, "name": name,
            "sha256": sha256_bytes(bytes(content)), "size": len(content),
        })
    return {
        "schema_version": BACKUP_SCHEMA_VERSION,
        "site": site,
        "created_at": created_at.astimezone(timezone.utc).isoformat(),
        "app_version": app_version,
        "encryption_key_present": bool(encryption_key_present),
        "off_host": bool(off_host),
        "encrypted": bool(encrypted),
        "artifacts": rows,
    }


def _secret_keys(value, path=""):
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            key_path = f"{path}.{key}" if path else str(key)
            if isinstance(key, str) and _SECRET_KEY.search(key) \
                    and not key.endswith("_present"):
                found.append(key_path)
            found.extend(_secret_keys(item, key_path))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found.extend(_secret_keys(item, f"{path}[{index}]"))
    return found


def _parse_time(value):
    if _aware(value):
        return value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if _aware(parsed) else None
    return None


def verify_backup_manifest(manifest, actual, *, now, expected_site=None,
                           max_age=BACKUP_RPO):
    """Verify a manifest against the artifacts actually present.

    ``actual`` maps artifact name to ``(sha256, size)`` as measured by the
    caller from storage. Every problem is a named gap; ``ok`` needs none.
    """
    gaps = []
    if not isinstance(manifest, dict) or not _aware(now):
        return VerificationResult(False, ("manifest_invalid",))
    if _secret_keys(manifest):
        gaps.append("manifest_contains_secret")
    if manifest.get("schema_version") != BACKUP_SCHEMA_VERSION:
        gaps.append("unsupported_schema_version")
    site = manifest.get("site")
    if not isinstance(site, str) or not site:
        gaps.append("site_missing")
    elif expected_site is not None and site != expected_site:
        gaps.append("site_mismatch")
    created = _parse_time(manifest.get("created_at"))
    if created is None:
        gaps.append("created_at_invalid")
    elif created > now + timedelta(minutes=5):
        gaps.append("created_at_in_future")
    elif now - created > max_age:
        gaps.append("backup_stale_beyond_rpo")
    if manifest.get("encryption_key_present") is not True:
        gaps.append("encryption_key_not_recorded")
    if manifest.get("off_host") is not True:
        gaps.append("backup_not_off_host")
    if manifest.get("encrypted") is not True:
        gaps.append("backup_not_encrypted")
    if not isinstance(manifest.get("app_version"), str) or not manifest["app_version"]:
        gaps.append("app_version_missing")

    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return VerificationResult(False, tuple(gaps + ["artifacts_missing"]))
    actual = actual if isinstance(actual, dict) else {}
    components, names, checked = [], [], []
    for row in artifacts:
        if not isinstance(row, dict):
            gaps.append("artifact_invalid")
            continue
        component, name = row.get("component"), row.get("name")
        digest, size = row.get("sha256"), row.get("size")
        components.append(component)
        if not isinstance(name, str) or not _ARTIFACT_NAME.fullmatch(name) \
                or name in (".", ".."):
            gaps.append("artifact_name_invalid")
            continue
        if name in names:
            gaps.append("artifact_duplicate")
            continue
        names.append(name)
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            gaps.append(f"checksum_invalid:{name}")
            continue
        if type(size) is not int or size <= 0:
            gaps.append(f"size_invalid:{name}")
            continue
        present = actual.get(name)
        if present is None:
            gaps.append(f"artifact_missing:{name}")
            continue
        try:
            actual_digest, actual_size = present
        except (TypeError, ValueError):
            gaps.append(f"artifact_unmeasured:{name}")
            continue
        if actual_digest != digest:
            gaps.append(f"checksum_mismatch:{name}")
        elif actual_size != size:
            gaps.append(f"size_mismatch:{name}")
        else:
            checked.append(name)
    for component in REQUIRED_BACKUP_COMPONENTS:
        if component not in components:
            gaps.append(f"component_missing:{component}")
    for component in components:
        if component not in REQUIRED_BACKUP_COMPONENTS:
            gaps.append(f"component_unknown:{component}")
    for name in actual:
        if name not in names:
            gaps.append(f"artifact_unexpected:{name}")
    return VerificationResult(not gaps, tuple(gaps), tuple(sorted(checked)))


# --------------------------------------------------------------------------
# Restore verification checklist
# --------------------------------------------------------------------------

# Mirrors runtime/verify-restore plus the tenant-isolation checks: a restore
# is verified only when every check was explicitly observed to pass.
RESTORE_CHECKS = (
    "manifest_verified",
    "isolated_target",
    "scheduler_paused",
    "emails_muted",
    "encryption_key_restored",
    "snapshot_match",
    "memberships_and_companies_match",
    "stock_ledger_match",
    "audit_history_match",
    "public_attachments_match",
    "private_attachments_match",
    "pending_work_match",
    "background_queue_empty",
    "tenant_isolation_verified",
    "revoked_access_denied",
)


@dataclass(frozen=True)
class RestoreResult:
    status: str  # "verified" | "incomplete" | "failed"
    missing: tuple = ()
    failed: tuple = ()
    gaps: tuple = ()


def evaluate_restore_verification(evidence, *, manifest_result=None,
                                  duration=None, rto=RESTORE_RTO):
    """Grade restore evidence; only explicit ``True`` counts as a pass."""
    evidence = evidence if isinstance(evidence, dict) else {}
    missing, failed, gaps = [], [], []
    for check in RESTORE_CHECKS:
        value = evidence.get(check)
        if value is True:
            continue
        if value is False:
            failed.append(check)
        elif value is None:
            missing.append(check)
        else:
            failed.append(check)
            gaps.append(f"evidence_not_boolean:{check}")
    for key in evidence:
        if key not in RESTORE_CHECKS:
            gaps.append(f"evidence_unknown:{key}")
    if manifest_result is None:
        if "manifest_verified" not in missing and "manifest_verified" not in failed:
            missing.append("manifest_verified")
    elif not isinstance(manifest_result, VerificationResult) or not manifest_result.ok:
        failed.append("manifest_verified")
        gaps.append("manifest_not_verified")
    if duration is None:
        missing.append("restore_duration")
    else:
        if not isinstance(duration, timedelta) or duration < timedelta(0):
            gaps.append("duration_invalid")
            failed.append("restore_duration")
        elif duration > rto:
            gaps.append("restore_exceeded_rto")
            failed.append("restore_duration")
    failed = tuple(dict.fromkeys(failed))
    if failed or gaps:
        status = "failed"
    elif missing:
        status = "incomplete"
    else:
        status = "verified"
    return RestoreResult(status, tuple(missing), failed, tuple(gaps))


# --------------------------------------------------------------------------
# Retention and deletion
# --------------------------------------------------------------------------

# Configurable defaults, not legal advice: daily backups for two weeks, one
# per week for eight weeks, one per month for a year.
BACKUP_DAILY_DAYS = 14
BACKUP_WEEKLY_DAYS = 56
BACKUP_MONTHLY_DAYS = 365
RETENTION_DAYS = {
    "export": 30,
    "operational_log": 90,
    "deleted_tenant": 30,  # grace period before purge
    "audit_history": 2555,
}


@dataclass(frozen=True)
class BackupRecord:
    backup_id: str
    created_at: datetime
    verified: bool = False
    legal_hold: bool = False


def evaluate_backup_retention(records, *, now):
    """Map backup id -> (action, reason); action is keep/delete_candidate.

    The latest verified backup and anything on legal hold are always kept,
    whatever their age, so retention can never remove the last good copy.
    """
    rows = [r for r in records or ()
            if isinstance(r, BackupRecord) and r.backup_id and _aware(r.created_at)]
    rows.sort(key=lambda r: r.created_at, reverse=True)
    latest_verified = next((r.backup_id for r in rows if r.verified), None)
    decisions, kept_weeks, kept_months = {}, set(), set()
    for record in rows:
        age_days = (now - record.created_at).days if _aware(now) else -1
        week = record.created_at.isocalendar()[:2]
        month = (record.created_at.year, record.created_at.month)
        if record.legal_hold:
            action, reason = "keep", "legal_hold"
        elif record.backup_id == latest_verified:
            action, reason = "keep", "latest_verified"
        elif age_days < 0:
            action, reason = "keep", "created_in_future"
        elif age_days <= BACKUP_DAILY_DAYS:
            action, reason = "keep", "daily_retention"
        elif age_days <= BACKUP_WEEKLY_DAYS and week not in kept_weeks:
            action, reason = "keep", "weekly_retention"
        elif age_days <= BACKUP_MONTHLY_DAYS and month not in kept_months:
            action, reason = "keep", "monthly_retention"
        else:
            action, reason = "delete_candidate", "retention_expired"
        if action == "keep":
            kept_weeks.add(week)
            kept_months.add(month)
        decisions[record.backup_id] = (action, reason)
    return decisions


def deletion_decision(category, *, created_at, now, legal_hold=False,
                      approved_by=None, newer_verified_backup=False):
    """Whether data of ``category`` may be purged now, fail-closed."""
    if category not in RETENTION_DAYS and category != "backup":
        return Decision(False, "unknown_category")
    if legal_hold:
        return Decision(False, "legal_hold")
    if not approved_by:
        return Decision(False, "deletion_not_approved")
    if not _aware(created_at) or not _aware(now) or created_at > now:
        return Decision(False, "invalid_timestamps")
    if category == "backup":
        if not newer_verified_backup:
            return Decision(False, "no_newer_verified_backup")
        if now - created_at <= timedelta(days=BACKUP_MONTHLY_DAYS):
            return Decision(False, "within_retention")
        return Decision(True, "purge_due")
    if now - created_at <= timedelta(days=RETENTION_DAYS[category]):
        return Decision(False, "within_retention")
    return Decision(True, "purge_due")


# --------------------------------------------------------------------------
# Performance budgets
# --------------------------------------------------------------------------

# The issue budget table, shared with the pilot latency capture so the two
# cannot drift apart: p95 per action, in milliseconds.
PERFORMANCE_BUDGETS_MS = dict(BUDGET_MS)
PERFORMANCE_MIN_SAMPLES = MIN_SAMPLES


def latency_budget_ms(action):
    return PERFORMANCE_BUDGETS_MS.get(action) if isinstance(action, str) else None


def _nearest_rank(ordered, percentile):
    return ordered[(percentile * len(ordered) + 99) // 100 - 1]


def evaluate_latency(samples, *, min_samples=PERFORMANCE_MIN_SAMPLES):
    """Grade latency samples (ms, or ``(ms, ok)`` pairs) against budgets.

    Mirrors ``pilot_performance.assess``: insufficient evidence is
    ``unverified``, never a pass; any failure or p95 over budget misses.
    """
    samples = samples if isinstance(samples, dict) else {}
    gaps, actions = [], {}
    for action in samples:
        if action not in PERFORMANCE_BUDGETS_MS:
            gaps.append(f"unknown_action:{action}")
    for action, budget in PERFORMANCE_BUDGETS_MS.items():
        values, failures, invalid = [], 0, False
        for sample in samples.get(action) or ():
            ok = True
            if isinstance(sample, (tuple, list)):
                if len(sample) != 2:
                    invalid = True
                    continue
                sample, ok = sample
            if isinstance(sample, bool) or not isinstance(sample, (int, float)) \
                    or sample != sample or sample in (float("inf"), float("-inf")) \
                    or sample < 0 or not isinstance(ok, bool):
                invalid = True
                continue
            values.append(float(sample))
            failures += not ok
        values.sort()
        p95 = _nearest_rank(values, 95) if values else None
        actions[action] = {
            "budget_ms": budget,
            "attempts": len(values),
            "failures": failures,
            "p50_ms": _nearest_rank(values, 50) if values else None,
            "p95_ms": p95,
            "p99_ms": _nearest_rank(values, 99) if values else None,
            "over_budget": p95 is not None and p95 > budget,
        }
        if invalid:
            gaps.append(f"invalid_samples:{action}")
        if len(values) < min_samples:
            gaps.append(f"insufficient_samples:{action}")
    missed = any(a["over_budget"] or a["failures"] for a in actions.values())
    status = "unverified" if gaps else "targets_missed" if missed else "targets_met"
    return {"status": status, "gaps": gaps, "actions": actions}


# --------------------------------------------------------------------------
# Log redaction
# --------------------------------------------------------------------------

REDACTED = "[redacted]"


def redact_sensitive(value):
    """Copy ``value`` with credential-like fields redacted, recursively."""
    if isinstance(value, dict):
        return {
            key: REDACTED if isinstance(key, str) and _SECRET_KEY.search(key)
            and not key.endswith("_present") else redact_sensitive(item)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [redact_sensitive(item) for item in value]
    return value
