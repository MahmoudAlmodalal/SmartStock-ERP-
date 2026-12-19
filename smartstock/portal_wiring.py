"""SS-16 (#52) portal wiring: strict row/config parsing over portal_policy.

Authored fresh for the wiring slice. Site config keys (all fail-closed):
- ``smartstock_portal_grants``: {account_id: {customer_id, company_id,
  contact_id, grant_active}}; unconfigured accounts are denied and a grant
  is active only when explicitly true.
- ``smartstock_notification_preferences``: {recipient_id: {channel:
  opted_out_bool}}; malformed entries never opt anyone in or out silently
  for essential messages.
- ``smartstock_integration_connections``: {connection_id: {kind, approved,
  test_environment_qualified, mode}}; only explicit true approves.
- ``smartstock_webhook_secrets``: {connection_id: secret} for HMAC checks;
  secrets are read from config only, never from request rows.

Previews/decisions only: no persistence, sending, downloads or remote
calls here. Scope is revalidated on every preview via portal_policy.
"""

from datetime import date

try:
    from smartstock.portal_policy import (
        IntegrationCall, IntegrationConnection, Notification, PortalAccount,
        PortalDocument, PortalError, PortalOrder, PortalRepair,
        RepairEstimate, accept_webhook_event, approval_alerts,
        decide_estimate, dedupe_alerts, download_document,
        enqueue_notification, failure_alerts, low_stock_alerts,
        overdue_transfer_alerts, record_delivery, request_return,
        require_connection_allowed, retry_integration_call,
        retry_notification, start_integration_call, verify_webhook_signature,
        view_order, view_repair, visible_orders,
    )
except ImportError:  # pragma: no cover - flat layout in some test runners
    from portal_policy import (  # type: ignore
        IntegrationCall, IntegrationConnection, Notification, PortalAccount,
        PortalDocument, PortalError, PortalOrder, PortalRepair,
        RepairEstimate, accept_webhook_event, approval_alerts,
        decide_estimate, dedupe_alerts, download_document,
        enqueue_notification, failure_alerts, low_stock_alerts,
        overdue_transfer_alerts, record_delivery, request_return,
        require_connection_allowed, retry_integration_call,
        retry_notification, start_integration_call, verify_webhook_signature,
        view_order, view_repair, visible_orders,
    )


def _row(row, allowed, required):
    if not isinstance(row, dict):
        raise PortalError("invalid_row")
    if set(row) - set(allowed):
        raise PortalError("unknown_row_fields")
    for field in required:
        if field not in row or row[field] is None:
            raise PortalError(f"missing_{field}")
    return row


def _iso_date(value, field):
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise PortalError(f"invalid_{field}")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise PortalError(f"invalid_{field}") from None


def _bool(value, field):
    if type(value) is not bool:
        raise PortalError(f"invalid_{field}")
    return value


def _config_map(config, key):
    if not isinstance(config, dict):
        raise PortalError("portal_not_configured")
    value = config.get(key)
    return value if isinstance(value, dict) else {}


def account_from_config(config, account_id):
    """Fail-closed: unknown account or non-true grant -> no access."""
    if not isinstance(account_id, str) or not account_id.strip():
        raise PortalError("portal_not_configured")
    grants = _config_map(config, "smartstock_portal_grants")
    grant = grants.get(account_id.strip())
    if not isinstance(grant, dict):
        raise PortalError("portal_not_configured")
    _row(grant, ("customer_id", "company_id", "contact_id", "grant_active"),
         ("customer_id", "company_id", "contact_id"))
    return PortalAccount(
        account_id.strip(), grant["customer_id"], grant["company_id"],
        grant["contact_id"],
        grant_active=grant.get("grant_active") is True)


def parse_order_row(row):
    _row(row, ("order_id", "customer_id", "company_id", "status",
               "delivered_quantity"),
         ("order_id", "customer_id", "company_id"))
    return PortalOrder(row["order_id"], row["customer_id"], row["company_id"],
                       status=row.get("status", "confirmed"),
                       delivered_quantity=row.get("delivered_quantity", 0))


def parse_repair_row(row):
    _row(row, ("repair_id", "customer_id", "company_id", "status",
               "warranty_until"),
         ("repair_id", "customer_id", "company_id"))
    warranty = row.get("warranty_until")
    return PortalRepair(
        row["repair_id"], row["customer_id"], row["company_id"],
        status=row.get("status", "received"),
        warranty_until=_iso_date(warranty, "warranty_until")
        if warranty is not None else None)


def parse_document_row(row):
    _row(row, ("document_id", "kind", "customer_id", "company_id"),
         ("document_id", "kind", "customer_id", "company_id"))
    return PortalDocument(row["document_id"], row["kind"],
                          row["customer_id"], row["company_id"])


def parse_estimate_row(row):
    _row(row, ("estimate_id", "repair_id", "customer_id", "company_id",
               "amount_cents", "expires_on", "status"),
         ("estimate_id", "repair_id", "customer_id", "company_id",
          "amount_cents", "expires_on"))
    return RepairEstimate(
        row["estimate_id"], row["repair_id"], row["customer_id"],
        row["company_id"], row["amount_cents"],
        _iso_date(row["expires_on"], "expires_on"),
        status=row.get("status", "pending"))


def order_list_preview(account, order_rows, *, session_customer_id=None):
    orders = visible_orders(account, [parse_order_row(r)
                                      for r in order_rows or ()],
                            session_customer_id=session_customer_id)
    return tuple({"order_id": o.order_id, "status": o.status,
                  "delivered_quantity": o.delivered_quantity}
                 for o in orders)


def order_preview(account, row, *, session_customer_id=None):
    order = view_order(account, parse_order_row(row),
                       session_customer_id=session_customer_id)
    return {"order_id": order.order_id, "status": order.status,
            "delivered_quantity": order.delivered_quantity}


def repair_preview(account, row, *, session_customer_id=None):
    repair = view_repair(account, parse_repair_row(row),
                         session_customer_id=session_customer_id)
    return {"repair_id": repair.repair_id, "status": repair.status,
            "warranty_until": repair.warranty_until.isoformat()
            if repair.warranty_until else None}


def document_download_preview(account, row, *, session_customer_id=None):
    """Permission rechecked at download time, not just when listed."""
    document_id = download_document(account, parse_document_row(row),
                                    session_customer_id=session_customer_id)
    return {"document_id": document_id, "kind": row["kind"]}


def estimate_decision_preview(account, row, *, decision, on,
                              decision_reference):
    decided = decide_estimate(account, parse_estimate_row(row),
                              decision=decision,
                              on=_iso_date(on, "decision_date"),
                              decision_reference=decision_reference)
    return {"estimate_id": decided.estimate_id, "status": decided.status,
            "decided_by": decided.decided_by,
            "decided_on": decided.decided_on.isoformat(),
            "decision_reference": decided.decision_reference}


def return_request_preview(account, order_row, *, request_id, quantity,
                           reason, open_return_quantity=0):
    request = request_return(account, parse_order_row(order_row),
                             request_id=request_id, quantity=quantity,
                             reason=reason,
                             open_return_quantity=open_return_quantity)
    return {"request_id": request.request_id, "order_id": request.order_id,
            "quantity": request.quantity, "status": request.status}


def _opted_out(config, recipient_id, channel):
    prefs = _config_map(config, "smartstock_notification_preferences")
    recipient = prefs.get(recipient_id)
    if not isinstance(recipient, dict):
        return False
    return recipient.get(channel) is True


def notification_preview(config, row, *, seen_dedupe_keys=()):
    """Post-commit, deduplicated enqueue decision; nothing is sent here."""
    _row(row, ("business_event_id", "recipient_id", "channel", "template",
               "committed", "essential", "marketing"),
         ("business_event_id", "recipient_id", "channel", "template",
          "committed"))
    decision = enqueue_notification(
        business_event_id=row["business_event_id"],
        recipient_id=row["recipient_id"], channel=row["channel"],
        template=row["template"],
        committed=_bool(row["committed"], "committed"),
        seen_dedupe_keys=seen_dedupe_keys,
        opted_out=_opted_out(config, row["recipient_id"], row["channel"]),
        essential=_bool(row.get("essential", False), "essential"),
        marketing=_bool(row.get("marketing", False), "marketing"))
    note = decision.notification
    return {"dedupe_key": note.dedupe_key, "status": note.status,
            "deduplicated": decision.deduplicated}


def parse_notification_row(row):
    _row(row, ("business_event_id", "recipient_id", "channel", "template",
               "status", "attempts", "essential"),
         ("business_event_id", "recipient_id", "channel", "template"))
    return Notification(row["business_event_id"], row["recipient_id"],
                        row["channel"], row["template"],
                        status=row.get("status", "queued"),
                        attempts=row.get("attempts", 0),
                        essential=_bool(row.get("essential", False),
                                        "essential"))


def delivery_preview(row, *, delivered):
    note = record_delivery(parse_notification_row(row),
                           delivered=_bool(delivered, "delivered"))
    return {"dedupe_key": note.dedupe_key, "status": note.status,
            "attempts": note.attempts}


def notification_retry_preview(row):
    note = retry_notification(parse_notification_row(row))
    return {"dedupe_key": note.dedupe_key, "status": note.status,
            "attempts": note.attempts}


def alert_preview(row, *, seen_dedupe_keys=()):
    _row(row, ("kind", "sku", "available", "reorder_level",
               "already_alerted_unresolved", "transfer_id", "due_on",
               "as_of", "approval_id", "amount_cents", "threshold_cents",
               "reference"), ("kind",))
    kind = row["kind"]
    if kind == "low_stock":
        alerts = low_stock_alerts(
            sku=row.get("sku"), available=row.get("available"),
            reorder_level=row.get("reorder_level"),
            already_alerted_unresolved=_bool(
                row.get("already_alerted_unresolved", False),
                "already_alerted_unresolved"))
    elif kind == "overdue_transfer":
        alerts = overdue_transfer_alerts(
            transfer_id=row.get("transfer_id"),
            due_on=_iso_date(row.get("due_on"), "due_on"),
            as_of=_iso_date(row.get("as_of"), "as_of"))
    elif kind == "approval_pending":
        alerts = approval_alerts(approval_id=row.get("approval_id"),
                                 amount_cents=row.get("amount_cents"),
                                 threshold_cents=row.get("threshold_cents"))
    elif kind in ("failed_export", "failed_payment"):
        alerts = failure_alerts(kind=kind, reference=row.get("reference"))
    else:
        raise PortalError("invalid_alert_kind")
    return tuple({"kind": a.kind, "subject_ref": a.subject_ref,
                  "recipient_role": a.recipient_role,
                  "severity": a.severity, "dedupe_key": a.dedupe_key}
                 for a in dedupe_alerts(alerts,
                                        seen_dedupe_keys=seen_dedupe_keys))


def connection_from_config(config, connection_id):
    """Fail-closed: unknown connection, or approval not explicitly true."""
    if not isinstance(connection_id, str) or not connection_id.strip():
        raise PortalError("integration_not_configured")
    connections = _config_map(config, "smartstock_integration_connections")
    entry = connections.get(connection_id.strip())
    if not isinstance(entry, dict):
        raise PortalError("integration_not_configured")
    _row(entry, ("kind", "approved", "test_environment_qualified", "mode"),
         ("kind",))
    connection = IntegrationConnection(
        connection_id.strip(), entry["kind"],
        approved=entry.get("approved") is True,
        test_environment_qualified=(
            entry.get("test_environment_qualified") is True),
        mode=entry.get("mode", "test"))
    require_connection_allowed(connection)
    return connection


def integration_call_preview(config, *, connection_id, operation,
                             business_ref, seen_idempotency_keys=()):
    connection = connection_from_config(config, connection_id)
    call = start_integration_call(
        connection, operation=operation, business_ref=business_ref,
        seen_idempotency_keys=seen_idempotency_keys)
    return {"connection_id": call.connection_id, "operation": call.operation,
            "idempotency_key": call.idempotency_key, "status": call.status}


def integration_retry_preview(row, *, remote_state):
    _row(row, ("connection_id", "operation", "idempotency_key", "status",
               "attempts"),
         ("connection_id", "operation", "idempotency_key"))
    call = IntegrationCall(row["connection_id"], row["operation"],
                           row["idempotency_key"],
                           status=row.get("status", "pending"),
                           attempts=row.get("attempts", 1))
    retried = retry_integration_call(call, remote_state=remote_state)
    return {"idempotency_key": retried.idempotency_key,
            "status": retried.status, "attempts": retried.attempts}


def webhook_preview(config, *, connection_id, payload, signature, event_id,
                    seen_event_ids=()):
    """Secret from config only; signature checked before replay check."""
    secrets = _config_map(config, "smartstock_webhook_secrets")
    secret = secrets.get(connection_id) \
        if isinstance(connection_id, str) else None
    if not isinstance(secret, str) or not secret.strip():
        raise PortalError("webhook_not_configured")
    verify_webhook_signature(payload=payload, signature=signature,
                             secret=secret)
    return {"event_id": accept_webhook_event(
        event_id=event_id, seen_event_ids=seen_event_ids), "accepted": True}
