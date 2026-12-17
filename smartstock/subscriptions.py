"""Site-local managed subscriptions. The operator entry points are private Bench commands."""

import json
import sys
from datetime import date

import frappe

from smartstock.access import AccessError
from smartstock.subscription_rules import Subscription, SubscriptionError

EVENT = "SmartStock Subscription Event"
SETTING = "smartstock_managed_subscription"
_APPEND = object()


def _operator():
    if getattr(frappe.local, "request", None) is not None or frappe.session.user != "Administrator":
        raise PermissionError("A local site operator is required.")
    if frappe.conf.get(SETTING) != 1:
        raise SubscriptionError("Enable managed subscriptions for this site first.")


def _locked():
    # One existing row per site, even before enrollment. Keep the lock through the
    # caller's transaction. Locking reads see concurrent commits under REPEATABLE READ.
    if not frappe.db.get_value("DocType", EVENT, "name", for_update=True):
        raise SubscriptionError("Install the subscription event schema first.")
    rows = frappe.db.sql(
        """SELECT event_number, operation_ref, event_json
           FROM `tabSmartStock Subscription Event` ORDER BY event_number FOR UPDATE""",
        as_dict=True,
    )
    subscription = Subscription()
    for number, row in enumerate(rows, 1):
        event = json.loads(row.event_json)
        if (row.event_number != number or not subscription.append(event)
                or event["operation_ref"] != row.operation_ref):
            raise SubscriptionError("Subscription event history does not reconcile.")
    return subscription


def _usage():
    return len(frappe.db.sql("SELECT name FROM `tabSmartStock Warehouse` WHERE active = 1 FOR UPDATE"))


def _today():
    return date.fromisoformat(frappe.utils.nowdate())


def _summary(subscription):
    today = _today()
    used = _usage()
    return {
        "revision": len(subscription.operations),
        "status": subscription.status(today),
        "plan": subscription.plan,
        "through": subscription.through.isoformat() if subscription.through else None,
        "grace_days": subscription.grace_days,
        "active_warehouses": used,
        "warehouse_limit": subscription.warehouse_limit,
        "can_expand": subscription.can_expand(today, used),
        "open_invoice": subscription.invoice_ref,
        "renew_through": subscription.renew_through.isoformat() if subscription.renew_through else None,
        "currency": "EUR",
        "outstanding_cents": subscription.outstanding_cents,
    }


def status():
    _operator()
    return _summary(_locked())


def history():
    _operator()
    return list(_locked().operations.values())


def record_from_stdin():
    """Keep billing references out of process listings and shell history."""
    _operator()
    return record(json.load(sys.stdin))


def record(event):
    """Record an operator action. Bench commits a successful command."""
    _operator()
    subscription = _locked()
    appended = subscription.append(event)
    if appended:
        doc = frappe.get_doc({
            "doctype": EVENT,
            "event_number": len(subscription.operations),
            "operation_ref": event["operation_ref"],
            "event_json": json.dumps(event, separators=(",", ":"), sort_keys=True),
        })
        doc.flags.subscription_append = _APPEND
        doc.insert(ignore_permissions=True)
    return {**_summary(subscription), "replayed": not appended}


def require_warehouse_expansion():
    if frappe.conf.get(SETTING) != 1:
        return
    if not _locked().can_expand(_today(), _usage()):
        raise AccessError(
            "warehouse_expansion_restricted", 403,
            "Contact the site operator before adding a warehouse.",
        )
