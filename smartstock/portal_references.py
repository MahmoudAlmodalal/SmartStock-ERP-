"""Stable customer references independent of document UUIDs and import keys."""
import re

import frappe
from frappe.model.naming import getseries


def next_reference(doctype, company, creation):
    prefix = "MNT-" if doctype == "SmartStock Repair" else f"SO-{frappe.utils.getdate(creation).year}-"
    key = f"SmartStock-{company}-{prefix}"
    # Lock even the first allocation of a new company/year before getseries.
    _ensure_series(key, 0)
    return prefix + getseries(key, 4)


def _ensure_series(key, minimum):
    frappe.db.sql(
        """INSERT INTO `tabSeries` (name, current) VALUES (%s, %s)
           ON DUPLICATE KEY UPDATE current = GREATEST(current, VALUES(current))""",
        (key, minimum),
    )


def validate_reference(doc):
    previous = doc.get_doc_before_save()
    if previous and (doc.portal_reference != previous.portal_reference or doc.company != previous.company):
        frappe.throw("The company and display code cannot be changed.")


def order_reference(order):
    external = (order.external_order_id or "").strip()
    if not external or re.fullmatch(r"(?:SO-)?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", external, re.I):
        return order.portal_reference
    return external


def execute():
    for doctype in ("SmartStock Order", "SmartStock Repair"):
        # Recover counters on sites with existing codes, including partial upgrades.
        for company, prefix, maximum in frappe.db.sql(
            f"""SELECT company, LEFT(portal_reference, IF(LEFT(portal_reference, 3)='SO-', 8, 4)),
                       MAX(CAST(SUBSTRING_INDEX(portal_reference, '-', -1) AS UNSIGNED))
                FROM `tab{doctype}` WHERE portal_reference IS NOT NULL AND portal_reference != ''
                GROUP BY 1, 2"""
        ):
            _ensure_series(f"SmartStock-{company}-{prefix}", maximum)
        while rows := frappe.get_all(
            doctype, filters={"portal_reference": ["is", "not set"]},
            fields=["name", "company", "creation"], order_by="creation asc, name asc", limit_page_length=500,
        ):
            for row in rows:
                reference = next_reference(doctype, row.company, row.creation)
                frappe.db.set_value(doctype, row.name, "portal_reference", reference, update_modified=False)
