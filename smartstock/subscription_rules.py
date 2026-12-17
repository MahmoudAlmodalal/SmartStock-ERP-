"""Operator-managed EUR subscriptions, independent of tenant business accounting."""

import re
from dataclasses import dataclass, field
from datetime import date


class SubscriptionError(ValueError):
    pass


def _reference(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_./-]{0,63}", value):
        raise SubscriptionError("Use an opaque reference of 1 to 64 characters.")
    return value


def _integer(value, minimum=1, maximum=2_147_483_647):
    if type(value) is not int or not minimum <= value <= maximum:
        raise SubscriptionError("Integer outside supported range.")
    return value


def _day(value):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise SubscriptionError("Expected a calendar date.") from None
    if parsed.isoformat() != value:
        raise SubscriptionError("Expected YYYY-MM-DD.")
    return parsed


FIELDS = {
    "enroll": {"plan", "warehouse_limit", "grace_days", "through"},
    "change_plan": {"plan", "warehouse_limit", "grace_days"},
    "invoice": {"invoice_ref", "amount_cents", "through"},
    "payment": {"invoice_ref", "amount_cents", "payment_ref"},
    "void_invoice": {"invoice_ref", "reason_ref"},
    "suspend": {"reason_ref"},
    "reactivate": {"reason_ref"},
}


@dataclass
class Subscription:
    through: date | None = None
    plan: str | None = None
    warehouse_limit: int = 0
    grace_days: int = 0
    suspended: bool = False
    invoice_ref: str | None = None
    renew_through: date | None = None
    outstanding_cents: int = 0
    paid_cents: int = 0
    invoices: set[str] = field(default_factory=set)
    payments: set[str] = field(default_factory=set)
    operations: dict[str, dict] = field(default_factory=dict)

    def status(self, today: date) -> str:
        if not self.through:
            return "unconfigured"
        if self.suspended:
            return "suspended"
        elapsed = (today - self.through).days
        if elapsed <= 0:
            return "active"
        return "grace" if elapsed <= self.grace_days else "expired"

    def can_expand(self, today: date, active: int) -> bool:
        return self.status(today) in ("active", "grace") and active < self.warehouse_limit

    def append(self, event: dict) -> bool:
        """Return False for an identical command, including its original revision."""
        if not isinstance(event, dict):
            raise SubscriptionError("Expected an event object.")
        kind = _reference(event.get("action"))
        common = {"action", "operator", "operation_ref", "revision"}
        if kind not in FIELDS or set(event) != common | FIELDS[kind]:
            raise SubscriptionError("Unexpected or missing event fields.")
        for key in event.keys() & {"operator", "operation_ref", "invoice_ref", "payment_ref", "reason_ref", "plan"}:
            _reference(event[key])
        revision = _integer(event["revision"], minimum=0)
        if "amount_cents" in event:
            _integer(event["amount_cents"])
        if "plan" in event:
            _integer(event["warehouse_limit"])
            _integer(event["grace_days"], 0, 365)
        ref = event["operation_ref"]
        # Frappe's default unique index treats references differing only by case as equal.
        key = ref.lower()
        if key in self.operations:
            if self.operations[key] != event:
                raise SubscriptionError("Operation reference already used with different input.")
            return False
        if revision != len(self.operations):
            raise SubscriptionError("Stale subscription revision. Refresh the status first.")
        if (kind == "enroll") != (self.through is None):
            raise SubscriptionError("Enroll exactly once before recording other events.")
        if kind in ("enroll", "change_plan"):
            if kind == "enroll":
                self.through = _day(event["through"])
            self.plan = event["plan"]
            self.warehouse_limit = event["warehouse_limit"]
            self.grace_days = event["grace_days"]
        elif kind == "invoice":
            end = _day(event["through"])
            invoice = event["invoice_ref"]
            if self.invoice_ref or invoice.lower() in self.invoices or end <= self.through:
                raise SubscriptionError("Require one new invoice extending the current term.")
            self.invoices.add(invoice.lower())
            self.invoice_ref = invoice
            self.renew_through = end
            self.outstanding_cents = event["amount_cents"]
        elif kind in ("payment", "void_invoice"):
            self._settle(event)
        else:
            suspend = kind == "suspend"
            if suspend == self.suspended:
                raise SubscriptionError("Manual suspension state is unchanged.")
            self.suspended = suspend
        self.operations[key] = event.copy()
        return True

    def _settle(self, event):
        if event["invoice_ref"] != self.invoice_ref:
            raise SubscriptionError("No matching open invoice.")
        if event["action"] == "void_invoice":
            if self.paid_cents:
                raise SubscriptionError("A partially paid invoice cannot be voided.")
        else:
            amount = event["amount_cents"]
            if event["payment_ref"].lower() in self.payments or amount > self.outstanding_cents:
                raise SubscriptionError("Duplicate payment or amount above the open balance.")
            self.payments.add(event["payment_ref"].lower())
            self.outstanding_cents -= amount
            self.paid_cents += amount
            if self.outstanding_cents:
                return
            self.through = self.renew_through
        self.paid_cents = self.outstanding_cents = 0
        self.invoice_ref = self.renew_through = None
