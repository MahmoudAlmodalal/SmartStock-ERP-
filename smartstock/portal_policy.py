"""SS-16 (#52) customer portal, notifications and integrations policy.

Pure, fail-closed decisions with no Frappe dependency, following the
``catalog_policy`` pattern. Persistence / delivery live elsewhere; this
module answers the portal questions callers must not re-derive:

- customer order / repair tracking with strict account + company scope
  isolation, revalidated on every read and document download (revoked
  contact grants and account switching never leak another customer);
- repair estimate approve / decline recorded once, return requests bounded
  by what was actually delivered;
- event-based, post-commit notifications deduplicated by business event +
  recipient, with safe idempotent retry that never duplicates the
  underlying transaction or a delivered message;
- low-stock / overdue-transfer / approval / failed-export alerts;
- external integrations only via approved connections in approved test
  environments, signed webhooks and replay protection. No unapproved
  marketplace messaging, no unsolicited marketing.
"""

import hashlib
import hmac
from dataclasses import dataclass, replace
from datetime import date

DOCUMENT_KINDS = ("delivery_note", "invoice", "warranty", "repair_report")
ORDER_STATUSES = ("confirmed", "in_progress", "shipped", "delivered",
                  "cancelled")
REPAIR_STATUSES = ("received", "diagnosing", "estimate_pending",
                   "in_repair", "ready", "returned")
ESTIMATE_STATUSES = ("pending", "approved", "declined", "expired")
CHANNELS = ("email", "sms", "in_app")
NOTIFICATION_STATUSES = ("queued", "delivered", "failed", "suppressed")
ALERT_KINDS = ("low_stock", "overdue_transfer", "approval_pending",
               "failed_export", "failed_payment")
INTEGRATION_KINDS = ("amazon_sp_api", "carrier", "webhook", "public_api")
MAX_NOTIFICATION_ATTEMPTS = 5


class PortalError(ValueError):
    """Invalid portal input or a policy refusal with a stable reason."""


def _text(value, field_name, limit=140):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise PortalError(f"invalid_{field_name}")
    return value.strip()


def _qty(value, field_name="quantity", *, allow_zero=False):
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise PortalError(f"invalid_{field_name}")
    return value


# ------------------------------------------------------------- portal scope

@dataclass(frozen=True)
class PortalAccount:
    account_id: str
    customer_id: str
    company_id: str
    contact_id: str
    grant_active: bool = True   # company-specific contact grant

    def __post_init__(self):
        for name in ("account_id", "customer_id", "company_id", "contact_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))


@dataclass(frozen=True)
class PortalOrder:
    order_id: str
    customer_id: str
    company_id: str
    status: str = "confirmed"
    delivered_quantity: int = 0

    def __post_init__(self):
        for name in ("order_id", "customer_id", "company_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))
        if self.status not in ORDER_STATUSES:
            raise PortalError("invalid_order_status")
        _qty(self.delivered_quantity, "delivered_quantity", allow_zero=True)


@dataclass(frozen=True)
class PortalRepair:
    repair_id: str
    customer_id: str
    company_id: str
    status: str = "received"
    warranty_until: date | None = None

    def __post_init__(self):
        for name in ("repair_id", "customer_id", "company_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))
        if self.status not in REPAIR_STATUSES:
            raise PortalError("invalid_repair_status")
        if self.warranty_until is not None \
                and not isinstance(self.warranty_until, date):
            raise PortalError("invalid_warranty_until")


def _require_scope(account, *, customer_id, company_id, session_customer_id=None):
    """Revalidate on every access; stale sessions / revoked grants fail."""
    if not isinstance(account, PortalAccount):
        raise PortalError("invalid_account")
    if account.grant_active is not True:
        raise PortalError("contact_grant_revoked")
    if session_customer_id is not None \
            and session_customer_id != account.customer_id:
        raise PortalError("account_switch_detected")
    if account.customer_id != customer_id or account.company_id != company_id:
        # Same refusal whether it exists or not: no cross-customer probing.
        raise PortalError("not_accessible")
    return True


def view_order(account, order, *, session_customer_id=None):
    if not isinstance(order, PortalOrder):
        raise PortalError("invalid_order")
    _require_scope(account, customer_id=order.customer_id,
                   company_id=order.company_id,
                   session_customer_id=session_customer_id)
    return order


def view_repair(account, repair, *, session_customer_id=None):
    if not isinstance(repair, PortalRepair):
        raise PortalError("invalid_repair")
    _require_scope(account, customer_id=repair.customer_id,
                   company_id=repair.company_id,
                   session_customer_id=session_customer_id)
    return repair


def visible_orders(account, orders, *, session_customer_id=None):
    """List views filter to the account's scope; nothing else leaks in."""
    if not isinstance(account, PortalAccount) or account.grant_active is not True:
        raise PortalError("contact_grant_revoked")
    if session_customer_id is not None \
            and session_customer_id != account.customer_id:
        raise PortalError("account_switch_detected")
    return tuple(order for order in orders or ()
                 if isinstance(order, PortalOrder)
                 and order.customer_id == account.customer_id
                 and order.company_id == account.company_id)


@dataclass(frozen=True)
class PortalDocument:
    document_id: str
    kind: str               # delivery_note | invoice | warranty | repair_report
    customer_id: str
    company_id: str

    def __post_init__(self):
        object.__setattr__(self, "document_id",
                           _text(self.document_id, "document_id", 64))
        if self.kind not in DOCUMENT_KINDS:
            raise PortalError("invalid_document_kind")
        for name in ("customer_id", "company_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))


def download_document(account, document, *, session_customer_id=None):
    """Permission is rechecked at download time, not just when listed."""
    if not isinstance(document, PortalDocument):
        raise PortalError("invalid_document")
    _require_scope(account, customer_id=document.customer_id,
                   company_id=document.company_id,
                   session_customer_id=session_customer_id)
    return document.document_id


# ------------------------------------------------------- estimates / returns

@dataclass(frozen=True)
class RepairEstimate:
    estimate_id: str
    repair_id: str
    customer_id: str
    company_id: str
    amount_cents: int
    expires_on: date
    status: str = "pending"
    decided_by: str | None = None
    decided_on: date | None = None
    decision_reference: str | None = None

    def __post_init__(self):
        for name in ("estimate_id", "repair_id", "customer_id", "company_id"):
            object.__setattr__(self, name, _text(getattr(self, name), name, 64))
        if type(self.amount_cents) is not int or self.amount_cents < 0:
            raise PortalError("invalid_amount")
        if not isinstance(self.expires_on, date):
            raise PortalError("invalid_expires_on")
        if self.status not in ESTIMATE_STATUSES:
            raise PortalError("invalid_estimate_status")


def decide_estimate(account, estimate, *, decision, on, decision_reference):
    """Approve / decline is recorded once, by the owning customer only."""
    if decision not in ("approved", "declined"):
        raise PortalError("invalid_decision")
    if not isinstance(estimate, RepairEstimate):
        raise PortalError("invalid_estimate")
    _require_scope(account, customer_id=estimate.customer_id,
                   company_id=estimate.company_id)
    if estimate.status != "pending":
        raise PortalError("estimate_already_decided")
    if not isinstance(on, date):
        raise PortalError("invalid_decision_date")
    if on > estimate.expires_on:
        raise PortalError("estimate_expired")
    return replace(estimate, status=decision, decided_by=account.contact_id,
                   decided_on=on,
                   decision_reference=_text(decision_reference,
                                            "decision_reference", 128))


@dataclass(frozen=True)
class ReturnRequest:
    request_id: str
    order_id: str
    customer_id: str
    quantity: int
    reason: str
    status: str = "requested"   # requested | approved | rejected | received


def request_return(account, order, *, request_id, quantity, reason,
                   open_return_quantity=0):
    """Remote return intake, bounded by delivered minus already-open."""
    view_order(account, order)
    if order.status != "delivered":
        raise PortalError("order_not_delivered")
    _qty(quantity)
    _qty(open_return_quantity, "open_return_quantity", allow_zero=True)
    if quantity + open_return_quantity > order.delivered_quantity:
        raise PortalError("return_exceeds_delivered")
    return ReturnRequest(_text(request_id, "request_id", 64), order.order_id,
                         account.customer_id, quantity,
                         _text(reason, "reason"))


# ------------------------------------------------------------ notifications

@dataclass(frozen=True)
class Notification:
    business_event_id: str   # e.g. "order:SO-1:shipped"
    recipient_id: str
    channel: str
    template: str
    status: str = "queued"
    attempts: int = 0
    essential: bool = False  # transactional/financial: ignores marketing opt-out

    def __post_init__(self):
        object.__setattr__(self, "business_event_id",
                           _text(self.business_event_id, "business_event_id", 128))
        object.__setattr__(self, "recipient_id",
                           _text(self.recipient_id, "recipient_id", 64))
        if self.channel not in CHANNELS:
            raise PortalError("invalid_channel")
        object.__setattr__(self, "template", _text(self.template, "template", 64))
        if self.status not in NOTIFICATION_STATUSES:
            raise PortalError("invalid_notification_status")
        _qty(self.attempts, "attempts", allow_zero=True)

    @property
    def dedupe_key(self):
        return f"{self.business_event_id}:{self.recipient_id}:{self.channel}"


@dataclass(frozen=True)
class EnqueueDecision:
    notification: Notification
    deduplicated: bool       # True = replay/duplicate, nothing new to send


def enqueue_notification(*, business_event_id, recipient_id, channel,
                         template, committed, seen_dedupe_keys=(),
                         opted_out=False, essential=False, marketing=False):
    """Post-commit only, deduplicated by business event + recipient.

    Replayed events return the existing decision instead of sending again.
    Unsolicited marketing is out of scope and refused outright.
    """
    if marketing:
        raise PortalError("unsolicited_marketing_not_supported")
    if committed is not True:
        raise PortalError("notification_before_commit")
    notification = Notification(business_event_id, recipient_id, channel,
                                template, essential=essential)
    if notification.dedupe_key in {str(k) for k in seen_dedupe_keys}:
        return EnqueueDecision(notification, deduplicated=True)
    if opted_out and not essential:
        return EnqueueDecision(replace(notification, status="suppressed"),
                               deduplicated=False)
    return EnqueueDecision(notification, deduplicated=False)


def record_delivery(notification, *, delivered):
    if notification.status not in ("queued", "failed"):
        raise PortalError("notification_not_sendable")
    return replace(notification,
                   status="delivered" if delivered else "failed",
                   attempts=notification.attempts + 1)


def retry_notification(notification):
    """Safe retry: same dedupe key, bounded attempts, never resend delivered."""
    if notification.status == "delivered":
        raise PortalError("already_delivered")
    if notification.status == "suppressed":
        raise PortalError("notification_suppressed")
    if notification.attempts >= MAX_NOTIFICATION_ATTEMPTS:
        raise PortalError("notification_retry_exhausted")
    return replace(notification, status="queued")  # dedupe_key unchanged


# ------------------------------------------------------------------- alerts

@dataclass(frozen=True)
class Alert:
    kind: str
    subject_ref: str
    recipient_role: str
    severity: str            # info | warning | critical
    dedupe_key: str


_ALERT_ROLES = {
    "low_stock": ("warehouse", "purchasing"),
    "overdue_transfer": ("warehouse", "branch_manager"),
    "approval_pending": ("manager",),
    "failed_export": ("finance",),
    "failed_payment": ("finance",),
}


def _alert(kind, subject_ref, severity="warning"):
    subject_ref = _text(subject_ref, "subject_ref", 64)
    return tuple(Alert(kind, subject_ref, role, severity,
                       f"alert:{kind}:{subject_ref}:{role}")
                 for role in _ALERT_ROLES[kind])


def low_stock_alerts(*, sku, available, reorder_level,
                     already_alerted_unresolved=False):
    """One alert per unresolved shortage; restock re-arms it."""
    _qty(available, "available", allow_zero=True)
    _qty(reorder_level, "reorder_level", allow_zero=True)
    if available > reorder_level or already_alerted_unresolved:
        return ()
    return _alert("low_stock", sku,
                  severity="critical" if available == 0 else "warning")


def overdue_transfer_alerts(*, transfer_id, due_on, as_of):
    if not isinstance(due_on, date) or not isinstance(as_of, date):
        raise PortalError("invalid_alert_date")
    if as_of <= due_on:
        return ()
    return _alert("overdue_transfer", transfer_id)


def approval_alerts(*, approval_id, amount_cents=None,
                    threshold_cents=None):
    severity = "critical" if (amount_cents is not None
                              and threshold_cents is not None
                              and amount_cents >= threshold_cents) else "warning"
    return _alert("approval_pending", approval_id, severity)


def failure_alerts(*, kind, reference):
    if kind not in ("failed_export", "failed_payment"):
        raise PortalError("invalid_alert_kind")
    return _alert(kind, reference, severity="critical")


def dedupe_alerts(alerts, *, seen_dedupe_keys=()):
    seen = {str(k) for k in seen_dedupe_keys}
    fresh = []
    for alert in alerts or ():
        if alert.dedupe_key not in seen:
            seen.add(alert.dedupe_key)
            fresh.append(alert)
    return tuple(fresh)


# -------------------------------------------------------------- integrations

@dataclass(frozen=True)
class IntegrationConnection:
    connection_id: str
    kind: str                # amazon_sp_api | carrier | webhook | public_api
    approved: bool = False
    test_environment_qualified: bool = False
    mode: str = "test"       # test | live

    def __post_init__(self):
        object.__setattr__(self, "connection_id",
                           _text(self.connection_id, "connection_id", 64))
        if self.kind not in INTEGRATION_KINDS:
            raise PortalError("invalid_integration_kind")
        if self.mode not in ("test", "live"):
            raise PortalError("invalid_integration_mode")


def require_connection_allowed(connection):
    """Approved connection + qualified test environment before any live use."""
    if not isinstance(connection, IntegrationConnection):
        raise PortalError("invalid_connection")
    if connection.approved is not True:
        raise PortalError("integration_not_approved")
    if connection.mode == "live" \
            and connection.test_environment_qualified is not True:
        raise PortalError("test_environment_not_qualified")
    return True


@dataclass(frozen=True)
class IntegrationCall:
    connection_id: str
    operation: str
    idempotency_key: str
    status: str = "pending"  # pending | succeeded | failed | uncertain
    attempts: int = 1

    def __post_init__(self):
        object.__setattr__(self, "connection_id",
                           _text(self.connection_id, "connection_id", 64))
        object.__setattr__(self, "operation",
                           _text(self.operation, "operation", 64))
        object.__setattr__(self, "idempotency_key",
                           _text(self.idempotency_key, "idempotency_key", 128))
        if self.status not in ("pending", "succeeded", "failed", "uncertain"):
            raise PortalError("invalid_call_status")
        _qty(self.attempts, "attempts")


def start_integration_call(connection, *, operation, business_ref,
                           seen_idempotency_keys=()):
    """Idempotent start: replaying the same business ref sends nothing new."""
    require_connection_allowed(connection)
    key = f"{connection.connection_id}:{operation}:{_text(business_ref, 'business_ref', 64)}"
    if key in {str(k) for k in seen_idempotency_keys}:
        raise PortalError("duplicate_integration_call")
    return IntegrationCall(connection.connection_id, operation, key)


def retry_integration_call(call, *, remote_state):
    """Retry only when the remote side provably did not apply the call."""
    if call.status == "succeeded":
        raise PortalError("call_already_succeeded")
    if remote_state == "applied":
        return replace(call, status="succeeded")  # adopt, do not resend
    if remote_state == "unknown":
        return replace(call, status="uncertain")  # quarantine, no blind retry
    if remote_state != "not_applied":
        raise PortalError("invalid_remote_state")
    if call.attempts >= MAX_NOTIFICATION_ATTEMPTS:
        raise PortalError("integration_retry_exhausted")
    return replace(call, status="pending", attempts=call.attempts + 1)


def verify_webhook_signature(*, payload: bytes, signature: str, secret: str):
    """Constant-time HMAC check; unsigned / wrongly signed webhooks refused."""
    if not isinstance(payload, (bytes, bytearray)) or not payload:
        raise PortalError("invalid_webhook_payload")
    _text(secret, "secret", 256)
    expected = hmac.new(secret.encode(), bytes(payload),
                        hashlib.sha256).hexdigest()
    if not isinstance(signature, str) \
            or not hmac.compare_digest(expected, signature.strip().lower()):
        raise PortalError("invalid_webhook_signature")
    return True


def accept_webhook_event(*, event_id, seen_event_ids=()):
    """Replay protection: an already-seen webhook event is a no-op refusal."""
    event_id = _text(event_id, "event_id", 128)
    if event_id in {str(i).strip() for i in seen_event_ids}:
        raise PortalError("webhook_event_replayed")
    return event_id
