"""Validate the selected billing facts against a finance-approved VAT profile."""

import re

EU = frozenset("AT BE BG HR CY CZ DE DK EE FI FR GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE".split())


class BillingReview(ValueError):
    pass


def resolve_billing(payload, profile):
    if not isinstance(payload, dict) or set(payload) - {"country", "buyer_type", "name", "vat_id", "verification_reference"}:
        raise BillingReview("Enter the buyer and destination details for billing review.")
    if not all(isinstance(value, str) and len(value) <= 140 for value in payload.values()):
        raise BillingReview("Billing fields must be text of at most 140 characters.")
    country = payload.get("country", "").strip().upper()
    group = payload.get("buyer_type", "")
    name = payload.get("name", "").strip()
    if country not in EU or group not in ("b2b", "b2c") or not name:
        raise BillingReview("Enter the buyer name, buyer type, and destination country in the EU.")
    vat = re.sub(r"\s+", "", payload.get("vat_id", "")).upper()
    reference = payload.get("verification_reference", "").strip()
    if vat and not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{2,16}", vat):
        raise BillingReview("Enter the buyer's VAT number with its country prefix.")
    if group == "b2b" and country != "DE" and (not vat or not reference):
        raise BillingReview("Cross-border business invoices require a verified VAT number and a verification reference.")
    if group == "b2c" and (vat or reference):
        raise BillingReview("Business VAT evidence cannot be attached to a consumer invoice.")
    rule = profile.get(f"{country}:{group}") if isinstance(profile, dict) else None
    template = rule.get("template") if isinstance(rule, dict) else None
    if not isinstance(template, str) or not template.strip():
        raise BillingReview("The destination and buyer type need an approved ERPNext tax template.")
    oss = rule.get("oss", False)
    if not isinstance(oss, bool) or (oss and (group != "b2c" or country == "DE")):
        raise BillingReview("OSS can only be configured for cross-border consumer sales.")
    return {
        "country": country, "buyer_type": group, "name": name, "vat_id": vat,
        "verification_reference": reference, "template": template.strip(), "oss": oss,
    }
