"""Refresh the audit from the checked-in screen matrix and current implementation.

Run from the repository root with python3 tools/product_trace.py. This maps
candidate evidence at area level. It never claims that a test covered an image.
"""
import ast
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/market-readiness"
API = ROOT / "smartstock/api/v1.py"

# Primary UI, candidate application entry points, entities, tests, control under review.
AREAS = {
    "signin": ("SignIn", "context accept_invitation", "User|SmartStock Invitation", "invitations", "Redeem an invitation once within its intended company"),
    "home": ("Dashboard", "context set_dashboard_view inbox save_workspace", "SmartStock Workspace Preference|SmartStock Notification", "dashboard inbox", "Switch companies without showing stale results"),
    "stock": ("App", "list_products list_balances list_movements stock_report_csv", "Bin|Stock Ledger Entry|SmartStock Location", "stock_report shelf_contents", "Separate on-hand, reserved, unavailable and available units"),
    "receiving": ("App", "post_receipt receipt_terms delivery_lines change_delivery_line", "SmartStock Receipt|Stock Entry|SmartStock Receiving Line", "receiving receipts", "Retry a lost response with the original operation reference"),
    "warehouse": ("Warehouse", "list_shelf_contents list_warehouses advance_supplier_rma", "SmartStock Warehouse|SmartStock Location|SmartStock Supplier RMA", "locations shelf_contents supplier_rma", "Scope duplicate shelf codes to their warehouses and isolate unavailable units"),
    "catalog": ("Catalog", "get_product trace_inventory create_supplier_order receive_supplier_order record_supplier_invoice record_supplier_payment", "SmartStock Company Product|SmartStock Supplier Order|Purchase Receipt|Purchase Invoice", "catalog suppliers inventory_trace", "Keep outstanding quantities and reconcile partial receipts with bills"),
    "blindCount": ("BlindCountWorkspace", "start_blind_count save_first_blind_count save_blind_recount preview_blind_count_review", "SmartStock Blind Count Baseline|SmartStock Blind Count Observation|SmartStock Blind Count Disposition", "blind_count_workspace blind_count_review", "Conceal expected stock and keep unresolved discrepancies held"),
    "orders": ("Orders", "create_direct_order import_orders confirm_order confirm_pick release_build complete_build dispatch_order issue_invoice record_customer_payment return_shipment", "SmartStock Order|Stock Reservation Entry|Work Order|Delivery Note|Sales Invoice|Payment Entry", "orders picking assembly invoice customer_payments", "Post stock once at shipment and preserve assembly genealogy"),
    "quotes": ("Quotes", "create_sales_customer save_sales_price_list create_sales_quote convert_sales_quote", "SmartStock Sales Customer|SmartStock Sales Quote|SmartStock Sales Price List", "quotes", "Retain agreed price and source quote on conversion"),
    "repairs": ("Repairs", "receive_repair repair_detail record_repair_approval issue_repair_part record_repair_installation record_repair_labor issue_repair_invoice", "SmartStock Repair|SmartStock Repair Activity|SmartStock Repair Installation|Sales Invoice", "repairs", "Separate parts issue from installation and prevent duplicate work"),
    "finance": ("Finance", "get_accounting_settings preview_accounting_batch create_accounting_batch create_datev_batch decide_datev_batch", "SmartStock Accounting Export Batch|SmartStock DATEV Batch|GL Entry", "invoice", "Require destination evidence for reconciliation"),
    "reports": ("Reports", "operations_summary operations_audit backlog_history manufacturing_overview stock_ageing_csv", "SmartStock Metric Snapshot|Stock Ledger Entry|SmartStock Membership Audit", "dashboard manufacturing stock_report", "Keep missing history separate from zero activity"),
    "members": ("Members", "list_members update_member create_invitation transfer_ownership update_company_profile", "SmartStock Company|SmartStock Company Membership|SmartStock Invitation", "members company_profile invitations fulfillment_access", "Keep an active owner and recheck granted permissions"),
    "portal": ("CustomerPortal", "portal_accounts portal_orders portal_repairs portal_warranties portal_document request_portal_return", "SmartStock Portal Access|SmartStock Portal Return|SmartStock Shipment", "customer_portal", "Show only granted accounts and avoid duplicate returns"),
    "access": ("Orders", "print_pick_list print_build_pick_list print_delivery_note print_invoice", "Work Order|Delivery Note|Sales Invoice", "picking invoice assembly", "Print without changing stock or balances"),
    "putaway": ("PutawayPreview", "", "", "", "Developer-only preview never posts a transfer"),
}


# These checks are review priorities, not assertions of a discovered defect.
BOUNDARIES = {
    "signin": ("Individual login or invitation", "Expired invitation reuse", "Rate-limited authentication"),
    "home": ("Active membership", "Previous company responses", "Dashboard fan-out"),
    "stock": ("view_stock and warehouse scope", "Unauthorized valuation or export", "Large Bin joins and CSV memory"),
    "receiving": ("receive_stock and warehouse assignment", "Duplicate posting after disconnect", "Company locks during scans"),
    "warehouse": ("Stock assignment or location management", "Wrong warehouse for shared shelf code", "Concurrent moves and shelf query size"),
    "catalog": ("Catalog or purchasing administration", "Cost access and amendment approval", "High SKU count and receipt history"),
    "blindCount": ("Enabled counter or independent review", "Expected quantities and self-approval", "Lease expiry during competing work"),
    "orders": ("Order manager or explicitly scoped action", "Over-allocation or duplicate financial effects", "Competing reservations and order detail fan-out"),
    "quotes": ("Order management", "Wrong customer price or duplicate conversion", "Catalog and quote history size"),
    "repairs": ("Order manager plus service policy", "Consent and diagnosis-only restrictions", "Long repair history and serial search"),
    "finance": ("manage_invoices", "Duplicate transfer or changed batch", "Period export size and ledger grouping"),
    "reports": ("Company administration plus data scope", "Cross-company totals or sensitive audit fields", "History growth and ageing queries"),
    "members": ("Owner or non-owner administration", "Concurrent last-owner change", "Membership locks"),
    "portal": ("Explicit customer grant", "Stale account or unintended download", "Parallel order and repair searches"),
    "access": ("Authorization for underlying document", "Internal shelf or cost disclosure", "PDF rendering and pagination"),
    "putaway": ("Development only", "Unintended posting", "No production timing evidence"),
}


def write_csv(name, rows):
    with (OUT / name).open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def endpoints():
    tree = ast.parse(API.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call) or ast.unparse(decorator.func) != "frappe.whitelist":
                continue
            opts = {item.arg: ast.literal_eval(item.value) for item in decorator.keywords}
            yield {
                "method": node.name,
                "verbs": "|".join(opts.get("methods", ["framework default"])),
                "guest_dispatch": opts.get("allow_guest", False),
                "source": f"smartstock/api/v1.py:{node.lineno}",
                "handlers": "|".join(sorted({
                    ast.unparse(call.func) for call in ast.walk(node)
                    if isinstance(call, ast.Call) and ast.unparse(call.func) not in {"_guard", "_body", "frappe.whitelist"}
                })),
            }


def main():
    methods = {row["method"]: row for row in endpoints()}
    tables = {}
    for f in sorted((ROOT / "smartstock/smartstock/doctype").glob("*/*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        tables[data["name"]] = {
            "entity": data["name"], "schema": str(f.relative_to(ROOT)), "fields": len(data["fields"]),
            "links": "|".join(sorted({field["options"] for field in data["fields"] if field["fieldtype"] in {"Link", "Table"}})),
            "unique_fields": "|".join(field["fieldname"] for field in data["fields"] if field.get("unique")),
        }
    with (OUT / "SCREEN_REVIEW_MATRIX.csv").open(encoding="utf-8-sig", newline="") as source:
        groups = defaultdict(list)
        for capture in csv.DictReader(source):
            groups[capture["id"]].append(capture)
    if len(groups) != 721:
        raise ValueError("Incomplete December 17 screen inventory")
    result = []
    for key, shots in groups.items():
        if len(shots) != 3 or {s["device"] for s in shots} != {"Desktop", "Tablet", "Mobile"}:
            raise ValueError(f"Missing or duplicate viewport for {key}")
        row = shots[0]
        area = row["prd"].split("#")[-1]
        component, candidates, entities, suites, rule = AREAS[area]
        permission, risk, performance = BOUNDARIES[area]
        notes = list(dict.fromkeys(s["visual_review_note"] for s in shots if s["visual_review_note"]))
        overflow = sum(int(s["overflow_px"]) > 0 for s in shots)
        classification = "implemented but unverified"
        if area == "putaway":
            classification = "not applicable"
        elif overflow or key in {"E0029", "E0030", "S0005", "F0023", "F0024"}:
            classification = "broken"
        elif area == "blindCount":
            classification = "partially implemented"
        ui = f"frontend/src/{component}.vue"
        tests = [f"smartstock/test_{name}.py" for name in suites.split()]
        if area == "putaway":
            tests.append("frontend/src/PutawayPreview.test.ts")
        if area == "portal":
            tests.extend(["frontend/src/CustomerPortal.test.ts", "frontend/e2e/portal-layout.mjs"])
        if key in {"E0029", "E0030"}:
            tests.append("frontend/e2e/quick-order-layout.mjs")
            ui = "frontend/src/QuickOrder.vue"
        if area == "access":
            candidates = row["route_or_method_template"].split(".")[-1]
        if area == "finance":
            tests.append("tests_unit/test_datev_reconciliation.py")
        if area == "repairs":
            tests.append("frontend/e2e/repair-layout.mjs")
        for filename in [ui, *tests]:
            if not (ROOT / filename).is_file():
                raise ValueError(filename)
        for entity in entities.split("|"):
            if entity.startswith("SmartStock ") and entity not in tables:
                raise ValueError(entity)
        result.append({
            "id": key, "requirement": row["prd"], "area": row["screen"], "step": row["action"],
            "displayed_account": row["sample_access"], "route": row["route_or_method_template"],
            "archive_paths": "|".join(s["archive_path"] for s in shots),
            "historical_overflow_count": overflow, "review_notes": " | ".join(notes),
            "baseline_classification": classification, "permission_boundary": permission,
            "security_or_integrity_review": risk, "performance_review": performance,
            "control": rule, "area_ui": ui,
            "candidate_endpoints": "|".join(methods[code]["method"] for code in candidates.split()),
            "area_entities": entities, "candidate_tests": "|".join(tests),
            "capture_environment": row["environment"], "backend_verification_from_capture": "not applicable" if area == "putaway" else "untested",
        })
    write_csv("REQUIREMENTS_TRACEABILITY_MATRIX.csv", result)
    write_csv("API_INVENTORY.csv", list(methods.values()))
    write_csv("SCHEMA_INVENTORY.csv", list(tables.values()))
    print(f"{len(result)} capture sets, {len(methods)} v1 methods, {len(tables)} SmartStock DocTypes")


if __name__ == "__main__":
    main()
