"""Migration rehearsal import into an isolated target site. Never runs on a site that is not marked as a target.

Run on the target with `bench --site SITE execute smartstock.migration.rehearse_file --kwargs '{"path": "/path/export.json"}'`.
The whole import is one unit: any failure rolls everything back. A rerun updates the same records, found by
their preserved UUIDs, so counts and identifiers do not change.
"""

import json
from collections import defaultdict
from decimal import Decimal
from typing import Any

import frappe

from smartstock import amazon_orders, fixtures, migration_rules
from smartstock.migration_validation import opening_ledgers_match, validate_migration
from smartstock.catalog import UNIT_UOM
from smartstock.orders import _as_erpnext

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
    target = frappe.conf.get("smartstock_migration_target")
    if not (target is True or (type(target) is int and target == 1)):
        raise MigrationRefused("This site is not marked as a migration target (site config smartstock_migration_target).")
    if any(frappe.conf.get(key) for key in ("smartstock_accounting_destination", "smartstock_notification_channel", "smartstock_datev", "smartstock_operations_email")):
        raise MigrationRefused("Accounting and notification delivery must be off on a rehearsal target.")
    if amazon_orders.enabled_profiles(frappe.conf.get("smartstock_amazon")):
        raise MigrationRefused("Amazon order intake must be off on a rehearsal target.")


def _check_target_company_identities(export: dict[str, Any]) -> None:
    """Prevent a new export from reusing or changing an existing company's identity."""
    for company in export["companies"]:
        public_id, name, abbreviation = company["id"], company["name"].strip(), company["abbr"]
        linked_name = frappe.db.get_value(COMPANY, public_id, "company")
        if linked_name and linked_name != name:
            raise MigrationRefused("This SmartStock company ID is already linked to a different ERPNext company.")
        linked_id = frappe.db.get_value(COMPANY, {"company": name}, "name")
        if linked_id and linked_id != public_id:
            raise MigrationRefused("This ERPNext company is already linked to a different SmartStock company ID.")
        existing = frappe.db.get_value("Company", {"name": name}, ["name", "abbr"], as_dict=True)
        if existing and (existing.name != name or existing.abbr != abbreviation):
            raise MigrationRefused("Use the exact name and abbreviation of the existing ERPNext company.")
        by_abbreviation = frappe.db.get_value("Company", {"abbr": abbreviation}, "name")
        if by_abbreviation and by_abbreviation != name:
            raise MigrationRefused("This abbreviation is already used by a different ERPNext company.")


def _apply(export: dict[str, Any]) -> None:
    abbr = {c["id"]: c["abbr"] for c in export["companies"]}
    erp = {c["id"]: c["name"].strip() for c in export["companies"]}
    for c in export["companies"]:
        fixtures._company(erp[c["id"]], c["abbr"], initialize=not frappe.get_all("Company", limit=1))
        fixtures._record(COMPANY, c["id"], company=erp[c["id"]], active=int(c.get("active", True)), legal_name=c.get("legal_name"), contact_email=c.get("contact_email"), address=c.get("address"))
    names: dict[str, str] = {}
    for w in export["warehouses"]:
        parent = frappe.db.get_value("Warehouse", {"company": erp[w["company_id"]], "is_group": 1, "parent_warehouse": ["is", "not set"]})
        label = names[w["id"]] = migration_rules.warehouse_label(w["name"])
        target = migration_rules.warehouse_document_name(label, abbr[w["company_id"]])
        node = fixtures._record("Warehouse", target, company=erp[w["company_id"]], warehouse_name=label, parent_warehouse=parent, is_group=1, disabled=0)
        fixtures._record(WAREHOUSE, w["id"], company=w["company_id"], warehouse=node, active=int(w.get("active", True)))
    company_of = {w["id"]: w["company_id"] for w in export["warehouses"]}
    for loc in export["locations"]:
        wid, code = loc["warehouse_id"], loc["code"].strip()
        parent = frappe.db.get_value(WAREHOUSE, wid, "warehouse")
        label = migration_rules.warehouse_label(names[wid], code)
        target = migration_rules.warehouse_document_name(label, abbr[company_of[wid]])
        leaf = fixtures._record("Warehouse", target, company=erp[company_of[wid]], warehouse_name=label, parent_warehouse=parent, is_group=0, disabled=0)
        fixtures._record(LOCATION, loc["id"], warehouse=wid, location_code=code, label=loc.get("label") or label, erpnext_warehouse=leaf, active=int(loc.get("active", True)))
    email = {u["id"]: u["email"].strip().lower() for u in export["users"]}
    for u in export["users"]:
        # No password and no welcome email: each person activates the account again on the new site.
        fixtures._user(email[u["id"]], enabled=u.get("enabled", True))
    for m in export["memberships"]:
        assigned = [a for a in m.get("warehouse_ids", [])]
        membership = fixtures._record(MEMBERSHIP, {"company": m["company_id"], "user": email[m["user_id"]]}, role=m["role"], active=int(m.get("active", False)), can_receive=int(bool(assigned)))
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
    emails = {u["id"]: u["email"].strip().lower() for u in export["users"]}
    assignments: dict[str, set[tuple[str, str]]] = defaultdict(set)
    active_companies = {c["id"] for c in export["companies"] if c.get("active", True)}
    expected_owners = {}
    for member in export["memberships"]:
        if member["role"] == "Owner" and member.get("active", False):
            expected_owners[member["company_id"]] = emails[member["user_id"]]
        assignments[member["company_id"]].update(
            (emails[member["user_id"]], warehouse) for warehouse in member.get("warehouse_ids", [])
        )
    rows = []
    for company, expected in report["counts"].items():
        memberships = frappe.get_all(MEMBERSHIP, {"company": company}, ["name", "user", "role", "active"])
        members = {m.name: m.user for m in memberships}
        actual_assignments = {
            (members[row.membership], row.warehouse)
            for row in frappe.get_all(ASSIGNMENT, {"membership": ["in", list(members)]}, ["membership", "warehouse"])
        } if members else set()
        assignment_match = actual_assignments == assignments[company]
        found = {
            "memberships": len(members),
            "products": frappe.db.count(PRODUCT, {"company": company}),
            "warehouses": frappe.db.count(WAREHOUSE, {"company": company}),
            "locations": len(frappe.get_all(LOCATION, {"warehouse": ["in", frappe.get_all(WAREHOUSE, {"company": company}, pluck="name") or [""]]}, pluck="name")),
        }
        owners = [m.user for m in memberships if m.role == "Owner" and m.active == 1]
        enabled_owner_match = company not in active_companies or (
            len(owners) == 1 and owners[0] == expected_owners.get(company)
            and bool(frappe.db.exists("User", {"name": owners[0], "enabled": 1}))
        )
        rows.append({
            "company": company, "expected": expected, "found": found, "active_owners": len(owners),
            "warehouse_assignments_match": assignment_match, "enabled_owner_match": enabled_owner_match,
            "match": found == expected and len(owners) == 1 and assignment_match and enabled_owner_match,
        })
    return {"companies": rows, "match": all(r["match"] for r in rows)}


def _check_opening_item_tracking(export: dict[str, Any]) -> None:
    """The opening balance document cannot preserve serial or batch identities."""
    checked: set[str] = set()
    for index, row in enumerate(export.get("opening_stock", []), start=1):
        product = row["product_id"]
        if product in checked:
            continue
        checked.add(product)
        mapped = frappe.db.get_value(PRODUCT, product, "item")
        item = frappe.db.get_value(
            "Item", mapped or {"item_code": product}, ["has_serial_no", "has_batch_no"], as_dict=True,
        )
        if item and (item.has_serial_no or item.has_batch_no):
            raise MigrationRefused(f"Opening stock row {index} maps to a tracked item and requires a separate rehearsal.")


def _opening_stock(export: dict[str, Any]) -> list[dict]:
    companies = defaultdict(dict)
    for row in export.get("opening_stock", []):
        product = frappe.db.get_value(PRODUCT, row["product_id"], "item")
        warehouse = frappe.db.get_value(LOCATION, row["location_id"], "erpnext_warehouse")
        companies[row["company_id"]][(product, warehouse)] = (
            row["quantity"], migration_rules.opening_rate(row["valuation_rate"]),
        )
    results = []
    for company_id, balances in sorted(companies.items()):
        company = frappe.db.get_value(COMPANY, company_id, "company", for_update=True)
        account = (frappe.conf.get("smartstock_migration_opening_accounts") or {}).get(company_id)
        if not account or not frappe.db.exists("Account", {
            "name": account, "company": company, "is_group": 0, "report_type": "Balance Sheet",
        }):
            raise MigrationRefused(f"Configure the approved opening balance account for company {company_id}.")
        opening = frappe.get_all("Stock Reconciliation", {
            "company": company, "purpose": "Opening Stock", "docstatus": 1,
        }, pluck="name")
        if len(opening) > 1:
            raise MigrationRefused(f"Multiple opening documents already exist for company {company_id}.")
        if opening:
            document = frappe.get_doc("Stock Reconciliation", opening[0])
            existing = {(row.item_code, row.warehouse): (row.qty, Decimal(str(row.valuation_rate))) for row in document.items}
            if existing != balances or document.expense_account != account:
                raise MigrationRefused(f"The approved balances differ from the posted opening for company {company_id}.")
        else:
            if frappe.db.exists("Stock Ledger Entry", {"company": company, "is_cancelled": 0}):
                raise MigrationRefused(f"Rehearse opening stock on a company with no stock movements ({company_id}).")
            with _as_erpnext():
                document = frappe.get_doc({
                    "doctype": "Stock Reconciliation", "company": company, "purpose": "Opening Stock", "expense_account": account,
                    "items": [{"item_code": item, "warehouse": shelf, "qty": qty, "valuation_rate": rate}
                              for (item, shelf), (qty, rate) in sorted(balances.items())],
                }).insert(ignore_permissions=True)
                document.submit()
        total = Decimal(0)
        for (item, shelf), (qty, rate) in balances.items():
            stock = frappe.db.get_value("Bin", {"item_code": item, "warehouse": shelf}, ["actual_qty", "stock_value"], as_dict=True)
            if not stock or Decimal(str(stock.actual_qty)) != qty or Decimal(str(stock.stock_value)) != qty * rate:
                raise MigrationRefused(f"Opening stock reconciliation differs for {item} at {shelf}.")
            total += qty * rate
        filters = {"company": company, "voucher_type": "Stock Reconciliation",
                   "voucher_no": document.name, "is_cancelled": 0}
        movements = frappe.get_all("Stock Ledger Entry", filters=filters,
                                   fields=["item_code", "warehouse", "qty_after_transaction", "stock_value_difference"])
        entries = frappe.get_all("GL Entry", filters=filters, fields=["account", "debit", "credit"])
        from erpnext.stock import get_warehouse_account_map
        accounts = {name: warehouse.account for name, warehouse in get_warehouse_account_map(company).items()}
        if not opening_ledgers_match(balances, account, movements, entries, accounts):
            raise MigrationRefused(f"The opening ledger differs from approved balances for company {company_id}.")
        results.append({"company_id": company_id, "stock_reconciliation": document.name, "lines": len(balances),
                        "value": str(total), "stock_ledger_rows": len(movements), "general_ledger_rows": len(entries)})
    return results


def rehearse(export: Any) -> dict[str, Any]:
    _guard()
    validation = validate_migration(export)
    if not validation.ok:
        raise MigrationRefused(json.dumps({"preflight": validation.errors}))
    report = {"counts": validation.company_counts, "checksums": validation.checksums}
    frappe.db.savepoint("smartstock_migration")
    try:
        _check_target_company_identities(export)
        _check_opening_item_tracking(export)
        _apply(export)
        result = reconcile(export, report)
        if not result["match"]:
            raise MigrationRefused(json.dumps({"reconciliation": result}))
        if "opening_stock" in export:
            result["opening_stock"] = _opening_stock(export)
    except BaseException:
        frappe.db.rollback(save_point="smartstock_migration")
        raise
    commit()
    return {"preflight": {"counts": report["counts"], "checksums": report["checksums"]}, "reconciliation": result}


def rehearse_file(path: str) -> None:
    try:
        with open(path, "rb") as handle:
            export = migration_rules.decode_export(handle.read())
    except migration_rules.ExportFileError as error:
        raise MigrationRefused(str(error)) from None
    print(json.dumps(rehearse(export), indent=2))
