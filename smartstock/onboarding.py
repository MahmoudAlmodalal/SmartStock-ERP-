"""Platform-operator onboarding of a legal company. Run with bench on the tenant site:

    bench --site SITE execute smartstock.onboarding.onboard_company \
        --kwargs '{"company_name": "...", "abbr": "...", "owner_email": "..."}'

It is not whitelisted, so no browser or API caller can reach it.
"""

import re
import uuid

import frappe

from smartstock.access import COMPANY, MEMBERSHIP
from smartstock.fixtures import _company
from smartstock.members import _record_audit


def onboard_company(company_name: str, abbr: str, owner_email: str) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .&'-]{1,138}", company_name or ""):
        raise ValueError("Use a company name of 2 to 140 plain characters.")
    if not re.fullmatch(r"[A-Z0-9]{2,5}", abbr or ""):
        raise ValueError("Use an abbreviation of 2 to 5 capital letters or digits.")
    if not frappe.db.exists("User", {"name": owner_email, "enabled": 1}):
        raise ValueError("The owner must be an enabled user on this site.")

    existing = frappe.db.get_value(COMPANY, {"company": company_name}, "name")
    if existing:
        company_id = existing
    else:
        _company(company_name, abbr, initialize=not frappe.db.exists("Company", {}))
        company_id = str(uuid.uuid4())
        doc = frappe.new_doc(COMPANY)
        doc.update({"company": company_name, "active": 1})
        doc.insert(set_name=company_id)
    if not frappe.db.exists(MEMBERSHIP, {"company": company_id, "user": owner_email}):
        membership = frappe.get_doc(
            {"doctype": MEMBERSHIP, "company": company_id, "user": owner_email,
             "role": "Owner", "active": 1, "can_receive": 0}
        ).insert(ignore_permissions=True)
        _record_audit(company_id, membership.name, owner_email, "platform operator",
                      "onboard", {}, {"role": "Owner"})
    frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)
    frappe.db.commit()
    return {"company_id": company_id, "company": company_name, "owner": owner_email}
