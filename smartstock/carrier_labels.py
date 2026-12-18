"""Company-scoped Shippo rates and labels for a posted ERPNext delivery note."""

import json
import os
import re
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4

import frappe

from smartstock import shipments
from smartstock.access import COMPANY, AccessError, public_uuid
from smartstock.members import _record_audit
from smartstock.orders import _invalid, _locked_order, _manager

LABEL = "SmartStock Carrier Label"
CARRIERS = ("DHL", "DPD", "UPS")
OBJECT_ID = re.compile(r"[0-9a-f]{32}")
ADDRESS_FIELDS = {"name", "company", "street1", "street2", "city", "state", "zip", "country", "phone", "email"}


class CarrierError(Exception):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _request(token, path, data=None):
    request = Request(
        "https://api.goshippo.com/" + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={"Authorization": f"ShippoToken {token}", "Content-Type": "application/json",
                 "Accept": "application/json", "SHIPPO-API-VERSION": "2018-02-08"},
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=12) as response:
            result = json.loads(response.read(2097152))
    except (HTTPError, URLError, TimeoutError, ValueError, OSError):
        raise CarrierError("Shipping provider did not return a usable response.") from None
    if not isinstance(result, dict):
        raise CarrierError("Invalid shipping provider response.")
    return result


def _profile(company):
    profiles = frappe.conf.get("smartstock_shippo") or {}
    profile = profiles.get(company) if isinstance(profiles, dict) else None
    return profile if isinstance(profile, dict) and profile.get("enabled") is True else {}


def _credentials(profile, carrier, *, buying=False):
    accounts = profile.get("accounts") or {}
    config = accounts.get(carrier) if isinstance(accounts, dict) and isinstance(carrier, str) else None
    account = config.get("account_id") if isinstance(config, dict) else None
    env = profile.get("token_env")
    token = os.environ.get(env, "") if isinstance(env, str) else ""
    if carrier not in CARRIERS or not isinstance(account, str) or not OBJECT_ID.fullmatch(account):
        raise _invalid("carrier", "Choose one of the company's configured carriers.")
    if not token.startswith(("shippo_test_", "shippo_live_")):
        raise AccessError("carrier_configuration", 409, "Configure a Shippo API token for this company.")
    if buying and token.startswith("shippo_live_") and profile.get("allow_live_purchases") is not True:
        raise AccessError("carrier_configuration", 409, "Enable live label purchases explicitly or use a test token.")
    return token, account


def _credential_id(token):
    return "test" if token.startswith("shippo_test_") else "live"


def _address(data, field):
    if not isinstance(data, dict) or set(data) - ADDRESS_FIELDS:
        raise _invalid(field, "Provide a structured shipping address.")
    if any(not isinstance(value, str) or len(value.strip()) > 140 for value in data.values()):
        raise _invalid(field, "Use text values of up to 140 characters.")
    clean = {key: value.strip() for key, value in data.items() if value.strip()}
    if not {"name", "street1", "city", "zip", "country"}.issubset(clean) or not re.fullmatch(r"[A-Za-z]{2}", clean["country"]):
        raise _invalid(field, "Enter name, street, city, postal code and a two-letter country code.")
    clean["country"] = clean["country"].upper()
    return clean


def _decimal(value, field, maximum):
    if type(value) not in (str, int, float) or len(str(value)) > 16:
        raise _invalid(field, "Enter a positive decimal number.")
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise _invalid(field, "Enter a positive decimal number.") from None
    if not parsed.is_finite() or not Decimal("0.01") <= parsed <= maximum or parsed.as_tuple().exponent < -3:
        raise _invalid(field, f"Use a value from 0.01 to {maximum} with up to three decimal places.")
    return format(parsed, "f")


def _parcel(data):
    limits = {"length": 300, "width": 300, "height": 300, "weight": 100}
    if not isinstance(data, dict) or set(data) != set(limits):
        raise _invalid("parcel", "Enter length, width and height in centimetres and weight in kilograms.")
    return {**{field: _decimal(data[field], field, limit) for field, limit in limits.items()}, "distance_unit": "cm", "mass_unit": "kg"}


def _context(company_id, order_id, shipment_id=None, *, write=False, active=False):
    access = _manager(public_uuid(company_id, "company_id"))
    if write:
        frappe.db.get_value(COMPANY, access.company_id, "name", for_update=True)
    order, _status = _locked_order(access, order_id)
    source = shipments.locate(order, shipment_id, write=write) or order
    if active and source.status != "dispatched":
        raise AccessError("order_state", 409, "Label purchases require an active delivery.")
    if not source.delivery_note or not frappe.db.exists("Delivery Note", {
        "name": source.delivery_note, "docstatus": 1, "is_return": 0, "company": access.erpnext_company,
    }):
        raise AccessError("order_state", 409, "Choose a posted delivery note to prepare its shipping label.")
    filters = {"company": access.company_id, "delivery_note": source.delivery_note}
    name = frappe.db.get_value(LABEL, filters, "name", for_update=write)
    return access, order, filters, frappe.get_doc(LABEL, name) if name else None


def _quote_expired(label):
    return not label.quoted_at or frappe.utils.now_datetime() > frappe.utils.add_to_date(label.quoted_at, minutes=15)


def _view(label):
    if not label:
        return None
    return {
        "reference": _metadata(label) if label.attempt else None,
        "quote_expired": label.status == "quoted" and _quote_expired(label),
        **{key: label.get(key) for key in (
            "delivery_note", "carrier", "status", "rate_id", "amount", "currency", "service", "transaction_id", "tracking_number",
        )},
    }


def info(company_id, order_id, shipment_id=None):
    access, _order, _scope, label = _context(company_id, order_id, shipment_id)
    profile = _profile(access.company_id)
    accounts = profile.get("accounts") or {}
    carriers = [carrier for carrier in CARRIERS if isinstance(accounts, dict) and carrier in accounts]
    env = profile.get("token_env")
    token = os.environ.get(env, "") if isinstance(env, str) else ""
    return {"carriers": carriers, "label": _view(label), "test_mode": token.startswith("shippo_test_")}


def tracking_for_delivery(company_id, delivery_note):
    return frappe.db.get_value(LABEL, {"company": company_id, "delivery_note": delivery_note, "status": "ready"},
                               ["carrier", "tracking_number", "credential_id"], as_dict=True)


def _call_args(payload, fields):
    unknown = sorted(set(payload) - {"company_id", "order_id", "shipment_id"} - set(fields))
    if unknown:
        raise _invalid(unknown[0], "Not accepted.")
    return payload.get("company_id"), payload.get("order_id"), payload.get("shipment_id")


def _pick_rate(data, account, configured_service):
    rates = []
    raw = data.get("rates")
    for rate in raw if isinstance(raw, list) else []:
        if not isinstance(rate, dict):
            continue
        rate_id = rate.get("object_id")
        currency = rate.get("currency")
        service = rate.get("servicelevel")
        if rate.get("carrier_account") != account or not isinstance(service, dict):
            continue
        if configured_service and service.get("token") != configured_service:
            continue
        if not isinstance(rate_id, str) or not OBJECT_ID.fullmatch(rate_id) or not isinstance(currency, str) or currency != "EUR":
            continue
        try:
            amount = Decimal(str(rate.get("amount")))
        except InvalidOperation:
            continue
        if amount.is_finite() and 0 <= amount <= 10000:
            rates.append((amount, rate_id, str(service.get("name") or service.get("token") or "")[:120]))
    if not rates:
        raise AccessError("carrier_unavailable", 409, "This carrier returned no matching EUR shipping rate.")
    amount, rate_id, service = min(rates)
    return {"amount": format(amount, "f"), "rate_id": rate_id, "currency": "EUR", "service": service}


def quote(payload):
    args = _call_args(payload, {"carrier", "recipient", "parcel"})
    access, _order, scope, label = _context(*args, write=True, active=True)
    if label and label.status in ("ready", "requesting", "needs_review"):
        raise AccessError("carrier_review", 409, "Check the existing label before requesting another quote.")
    profile = _profile(access.company_id)
    carrier = payload.get("carrier")
    token, account = _credentials(profile, carrier)
    recipient = _address(payload.get("recipient"), "recipient")
    sender = _address(profile.get("sender"), "sender")
    parcel = _parcel(payload.get("parcel"))
    try:
        data = _request(token, "shipments/", {
            "address_from": sender, "address_to": recipient, "parcels": [parcel],
            "carrier_accounts": [account], "async": False,
        })
    except CarrierError as error:
        raise AccessError("carrier_unavailable", 502, str(error)) from None
    rate = _pick_rate(data, account, profile["accounts"][carrier].get("service"))
    values = {**scope, **rate, "quoted_at": frappe.utils.now_datetime(), "carrier": carrier, "status": "quoted",
              "account_id": account, "credential_id": _credential_id(token),
              "attempt": None, "transaction_id": None, "tracking_number": None}
    if label:
        frappe.db.set_value(LABEL, label.name, values)
        label.reload()
    else:
        label = frappe.get_doc({"doctype": LABEL, **values}).insert(ignore_permissions=True)
    return _view(label)


def _settings(access, label, *, buying=False):
    token, account = _credentials(_profile(access.company_id), label.carrier, buying=buying)
    if label.account_id != account or label.credential_id != _credential_id(token):
        raise AccessError("carrier_configuration", 409, "Use the same token mode and carrier account as the quote.")
    return token


def _metadata(label):
    return f"smartstock:{label.name}:{label.attempt}"


def _apply_provider_result(label, result):
    if result.get("metadata") != _metadata(label) or result.get("test") is not (label.credential_id == "test"):
        raise AccessError("carrier_review", 409, "The transaction does not match this label attempt.")
    provider_id = result.get("object_id")
    if not isinstance(provider_id, str) or not OBJECT_ID.fullmatch(provider_id):
        raise AccessError("carrier_review", 409, "Invalid provider transaction reference.")
    if label.transaction_id and label.transaction_id != provider_id:
        raise AccessError("carrier_review", 409, "The provider transaction has changed.")
    tracking = result.get("tracking_number")
    valid_tracking = isinstance(tracking, str) and 0 < len(tracking.strip()) <= 120
    if result.get("status") == "SUCCESS" and valid_tracking:
        status = "ready"
    elif result.get("status") == "ERROR":
        status = "rejected"
    else:
        status = "needs_review"
    frappe.db.set_value(LABEL, label.name, {
        "transaction_id": provider_id, "tracking_number": tracking.strip() if valid_tracking else None, "status": status,
    })
    label.reload()


def purchase(payload):
    access, order, _scope, label = _context(*_call_args(payload, {"rate_id"}), write=True, active=True)
    if not label or label.rate_id != payload.get("rate_id"):
        raise AccessError("carrier_unavailable", 409, "Review a current shipping quote first.")
    if label.status in ("ready", "requesting", "needs_review"):
        return _view(label)
    if label.status != "quoted":
        raise AccessError("carrier_unavailable", 409, "Request a fresh shipping quote.")
    if _quote_expired(label):
        raise AccessError("carrier_quote_expired", 409, "Request a fresh shipping quote.")
    token = _settings(access, label, buying=True)
    frappe.db.set_value(LABEL, label.name, {"status": "requesting", "attempt": str(uuid4())})
    label.reload()
    # Persist the claim before calling the payment-bearing endpoint. An unclear outcome requires reconciliation.
    frappe.db.commit()
    try:
        result = _request(token, "transactions/", {"rate": label.rate_id, "label_file_type": "PDF", "async": False, "metadata": _metadata(label)})
        _apply_provider_result(label, result)
    except (CarrierError, AccessError):
        frappe.db.set_value(LABEL, label.name, "status", "needs_review")
        label.reload()
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "carrier_label_requested", {},
                  {"delivery_note": label.delivery_note, "status": label.status, "carrier": label.carrier, "transaction": label.transaction_id})
    return _view(label)


def reconcile(payload):
    access, order, _scope, label = _context(*_call_args(payload, {"transaction_id"}), write=True)
    if not label or label.status not in ("requesting", "needs_review", "ready"):
        raise AccessError("carrier_review", 409, "There is no label attempt to confirm.")
    provider_id = label.transaction_id or payload.get("transaction_id")
    if not isinstance(provider_id, str) or not OBJECT_ID.fullmatch(provider_id):
        raise _invalid("transaction_id", "Enter the transaction ID from Shippo.")
    if label.status == "requesting" and frappe.utils.now_datetime() < frappe.utils.add_to_date(label.modified, minutes=2):
        raise AccessError("carrier_review", 409, "Wait for the in-progress label request to finish.")
    token = _settings(access, label)
    try:
        result = _request(token, f"transactions/{provider_id}/")
    except CarrierError as error:
        raise AccessError("carrier_unavailable", 502, str(error)) from None
    if result.get("object_id") != provider_id:
        raise AccessError("carrier_review", 409, "The provider returned a different label transaction.")
    _apply_provider_result(label, result)
    _record_audit(access.company_id, order.name, order.external_order_id, access.actor, "carrier_label_checked", {},
                  {"delivery_note": label.delivery_note, "status": label.status, "transaction": label.transaction_id})
    return {**_view(label), "label_url": _label_url(result.get("label_url")) if label.status == "ready" else None}


def _label_url(url):
    if not isinstance(url, str) or len(url) > 4096:
        return None
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    allowed = {"shippo-delivery.s3.amazonaws.com", "shippo-delivery.s3.us-east-1.amazonaws.com"}
    if parsed.scheme == "https" and parsed.netloc in allowed:
        return url
    return None
