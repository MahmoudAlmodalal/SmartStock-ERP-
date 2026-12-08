"""Migration rehearsal import into an isolated target site. Never runs on a site that is not marked as a target.

Run on the target with `bench --site SITE execute smartstock.migration.rehearse_file --kwargs '{"path": "/path/export.json"}'`.
The whole import is one unit: any failure rolls everything back. A rerun updates the same records, found by
their preserved UUIDs, so counts and identifiers do not change.
"""

import json
from typing import Any

import frappe

from smartstock import fixtures, migration_rules
from smartstock.catalog import UNIT_UOM

COMPANY = "SmartStock Company"
WAREHOUSE = "SmartStock Warehouse"
LOCATION = "SmartStock Location"
MEMBERSHIP = "SmartStock Company Membership"
ASSIGNMENT = "SmartStock Warehouse Assignment"
PRODUCT = "SmartStock Company Product"


class MigrationRefused(Exception):
    """The site is not an isolated rehearsal target, or preflight failed."""


def commit() -> None:
    frappe.db.commit()


def _guard() -> None:
    if not frappe.conf.get("smartstock_migration_target"):
        raise MigrationRefused("This site is not marked as a migration target (site config smartstock_migration_target).")
    if frappe.conf.get("smartstock_accounting_destination"):
        raise MigrationRefused("Live accounting delivery must be off on a rehearsal target.")


def _apply(export: dict[str, Any]) -> None:
    abbr = {c["id"]: c["abbr"] for c in export["companies"]}
    erp = {c["id"]: c["name"].strip() for c in export["companies"]}
    for c in export["companies"]:
        fixtures._company(erp[c["id"]], c["abbr"], initialize=not frappe.get_all("Company", limit=1))
        fixtures._record(COMPANY, c["id"], company=erp[c["id"]], active=int(c.get("active", True)), legal_name=c.get("legal_name"), contact_email=c.get("contact_email"), address=c.get("address"))
    names: dict[str, str] = {}
    for w in export["warehouses"]:
        parent = frappe.db.get_value("Warehouse", {"company": erp[w["company_id"]], "is_group": 1, "parent_warehouse": ["is", "not set"]})
        names[w["id"]] = w["name"].strip()
        node = fixtures._record("Warehouse", f"{names[w['id']]} - {abbr[w['company_id']]}", company=erp[w["company_id"]], warehouse_name=names[w["id"]], parent_warehouse=parent, is_group=1, disabled=0)
        fixtures._record(WAREHOUSE, w["id"], company=w["company_id"], warehouse=node, active=int(w.get("active", True)))
    company_of = {w["id"]: w["company_id"] for w in export["warehouses"]}
    for loc in export["locations"]:
        wid, code = loc["warehouse_id"], loc["code"].strip()
        parent = frappe.db.get_value(WAREHOUSE, wid, "warehouse")
        leaf = fixtures._record("Warehouse", f"{names[wid]} {code} - {abbr[company_of[wid]]}", company=erp[company_of[wid]], warehouse_name=f"{names[wid]} {code}", parent_warehouse=parent, is_group=0, disabled=0)
        fixtures._record(LOCATION, loc["id"], warehouse=wid, location_code=code, label=loc.get("label") or f"{names[wid]} {code}", erpnext_warehouse=leaf, active=int(loc.get("active", True)))
    email = {u["id"]: u["email"].strip().lower() for u in export["users"]}
    for u in export["users"]:
        # No password and no welcome email: each person activates the account again on the new site.
        fixtures._user(email[u["id"]], enabled=bool(u.get("enabled", True)))
    for m in export["memberships"]:
        assigned = [a for a in m.get("warehouse_ids", [])]
        membership = fixtures._record(MEMBERSHIP, {"company": m["company_id"], "user": email[m["user_id"]]}, role=m["role"], active=int(bool(m.get("active"))), can_receive=int(bool(assigned)))
        for wid in assigned:
            fixtures._record(ASSIGNMENT, {"membership": membership, "warehouse": wid})
    group = frappe.db.get_value("Item Group", {"is_group": 0})
    for p in export["products"]:
        sku = migration_rules.canonical_sku(p["sku"])
        existing = frappe.db.get_value(PRODUCT, p["id"], "item")
        item = existing or fixtures._record("Item", {"item_code": p["id"]}, item_name=p["name"].strip(), item_group=group, stock_uom=UNIT_UOM[p["unit"]], is_stock_item=1, disabled=0)
        rate = p.get("approved_rate")
        fixtures._record(PRODUCT, p["id"], company=p["company_id"], sku=sku, barcode=p.get("barcode") or None, item=item, unit_code=p["unit"], approved_rate=rate if rate not in ("", None) else None, active=int(p.get("active", True)))


def reconcile(export: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """Compare the target against the export, company by company."""
    rows = []
    for company, expected in report["counts"].items():
        found = {
            "memberships": frappe.db.count(MEMBERSHIP, {"company": company}),
            "products": frappe.db.count(PRODUCT, {"company": company}),
            "warehouses": frappe.db.count(WAREHOUSE, {"company": company}),
            "locations": len(frappe.get_all(LOCATION, {"warehouse": ["in", frappe.get_all(WAREHOUSE, {"company": company}, pluck="name") or [""]]}, pluck="name")),
        }
        owners = frappe.db.count(MEMBERSHIP, {"company": company, "role": "Owner", "active": 1})
        rows.append({"company": company, "expected": expected, "found": found, "active_owners": owners, "match": found == expected and owners == 1})
    return {"companies": rows, "match": all(r["match"] for r in rows)}


def rehearse(export: Any) -> dict[str, Any]:
    _guard()
    report = migration_rules.preflight(export)
    if not report["ok"]:
        raise MigrationRefused(json.dumps({"preflight": report["errors"]}))
    frappe.db.savepoint("smartstock_migration")
    try:
        _apply(export)
        result = reconcile(export, report)
        if not result["match"]:
            raise MigrationRefused(json.dumps({"reconciliation": result}))
    except BaseException:
        frappe.db.rollback(save_point="smartstock_migration")
        raise
    commit()
    return {"preflight": {"counts": report["counts"], "checksums": report["checksums"]}, "reconciliation": result}


def rehearse_file(path: str) -> None:
    with open(path, encoding="utf-8") as handle:
        print(json.dumps(rehearse(json.load(handle)), indent=2))
