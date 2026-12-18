"""Refresh the audit from the checked-in screen matrix and current implementation.

Run from the repository root with python3 tools/product_trace.py. This maps
candidate evidence at area level and emits the SS-00 scenario register
(SCENARIO_REGISTER.csv). It never claims that a test covered an image, and
every register row stays verification_status=untested until a run on the
baseline candidate is recorded as evidence.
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


# SS-00 (#36) scenario register. The candidate is the release baseline under
# review; the captures predate it, so a capture is evidence of a simulated
# state at the capture revision, never proof of behaviour on the candidate.
BASELINE_CANDIDATE = "ce65c53"
CAPTURE_REVISION = "0237cfc"

# Primary spec issue (#37-#58) by capture area, with the adjacent specs that
# own sub-flows inside the area recorded as dependencies. Areas are the
# PRD anchors already used as AREAS/BOUNDARIES keys. Specs with no primary
# area (#39, #44, #45, #47, #49, #50, #54-#58) have no dedicated capture
# area; they appear only as dependencies until their owners split rows.
SPEC_BY_AREA = {
    "signin": (37, (54,)),
    "home": (51, (37, 53)),
    "stock": (41, (38, 42, 51)),
    "receiving": (40, (37, 39)),
    "warehouse": (41, (37, 40, 47)),
    "catalog": (38, (39, 40)),
    "blindCount": (42, (41,)),
    "orders": (43, (44, 45, 47, 48)),
    "quotes": (43, (38, 48)),
    "repairs": (46, (41, 47, 48)),
    "finance": (48, (50,)),
    "reports": (51, (42, 48, 49)),
    "members": (37, (54,)),
    "portal": (52, (43, 46, 47)),
    "access": (53, (44, 48)),
    "putaway": (40, (41, 53)),
}

EVIDENCE_BY_ENVIRONMENT = {
    "Local simulation": "simulated screenshot triplet (Desktop/Tablet/Mobile)",
    "Simulated response": "simulated-response screenshot triplet (Desktop/Tablet/Mobile)",
    "Developer preview": "developer-preview screenshot triplet (Desktop/Tablet/Mobile)",
    "Mock print": "mock-print screenshot triplet (Desktop/Tablet/Mobile)",
}

# Reconciliation of the still-open engineering issues #7-#11 against the
# candidate: one parent row for #7 plus one row per acceptance criterion of
# its children #8-#11 (5 + 4 + 5 + 4). Candidate code/scripts are named as
# evidence to check, not as proof; nothing here was run for this register.
# Fields: scenario_id, source issue, criterion, title, spec_issue, actor,
# prerequisites, steps, expected_outcome, candidate paths, dependencies.
RECONCILIATION = [
    ("REC-007", 7, "parent", "Reconcile ERP-002B tenant fixtures and receiving access against the candidate", 37,
     "Product owner / reviewer",
     "Issues #8-#11 acceptance criteria; disposable synthetic tenant fixtures only",
     "1) Re-run each #8-#11 criterion on the candidate image. 2) Record pass/fail per criterion with redacted evidence. 3) Close or re-scope #7 only from those results, not from code presence.",
     "Every #8-#11 criterion has a current pass/fail result on the candidate; #7 is closed, split or re-scoped from that evidence and no overlapping work is created.",
     "runtime/setup-tenant-fixtures; runtime/verify-tenant-fixtures; runtime/verify-receiving", "#8;#9;#10;#11;#36;#54"),
    ("REC-008-AC1", 8, "acceptance criterion 1", "Fixture task seeds Site A with two companies and differing roles", 37,
     "Developer / operator",
     "Qualified Phase 01 runtime; disposable Site A; synthetic users only",
     "1) Run the documented fixture task on a fresh disposable Site A. 2) Inspect the seeded companies, memberships and roles. 3) Re-run the task and confirm the same fixture state.",
     "Site A has two legal companies; one test user holds an active membership with a different role in each; forbidden and revoked access can be exercised; owner and administrator capability coverage is seeded.",
     "runtime/setup-tenant-fixtures; smartstock/fixtures.py", "#7;#36;#54"),
    ("REC-008-AC2", 8, "acceptance criterion 2", "GET context without company_id lists only active memberships", 37,
     "Signed-in SmartStock member",
     "Site A fixtures from REC-008-AC1; verified Site A HTTPS host",
     "1) Sign in as the two-company member. 2) Call GET context without company_id. 3) Repeat anonymously and as an inactive user.",
     "The response returns the current user and only their active company memberships; anonymous and inactive-user requests are denied.",
     "smartstock/api/v1.py; runtime/verify-tenant-fixtures", "#7;#36;#54"),
    ("REC-008-AC3", 8, "acceptance criterion 3", "Selecting a company returns that membership's capabilities", 37,
     "Member of two companies with different roles",
     "Site A fixtures; public company UUIDs for both companies",
     "1) Call GET context with each allowed company UUID. 2) Alternate explicit selections within the same session. 3) Compare capabilities per request.",
     "Each selection returns the capabilities of that membership in the Frappe success envelope, and alternating selections yield the correct capabilities every time.",
     "smartstock/api/v1.py; runtime/verify-tenant-fixtures", "#7;#36;#54"),
    ("REC-008-AC4", 8, "acceptance criterion 4", "Forbidden or inactive company selection is denied without disclosure", 37,
     "Signed-in member without access to the target company",
     "Site A fixtures including a forbidden company and an inactive company",
     "1) Request context for the forbidden company UUID. 2) Request a company operation for the inactive company as its authorized member. 3) Inspect both responses for leaked details.",
     "Both are denied; the forbidden response reveals neither company details nor whether the company is active.",
     "smartstock/api/v1.py; smartstock/access.py; runtime/verify-tenant-fixtures", "#7;#36;#54"),
    ("REC-008-AC5", 8, "acceptance criterion 5", "Revoked membership stops working in the live session", 37,
     "Company owner and the revoked member",
     "Site A fixtures; an established live session for the member to revoke",
     "1) Confirm the member can list and select the company. 2) Revoke the membership. 3) In the same session, list companies and select the revoked company again. 4) Record fixture/test commands and redacted results.",
     "After revocation the same session no longer lists the company and cannot select it; HTTPS verification evidence is recorded.",
     "runtime/verify-tenant-fixtures; smartstock/access.py", "#7;#36;#54"),
    ("REC-009-AC1", 9, "acceptance criterion 1", "Fixtures provision Site A and Site B with separate databases", 37,
     "Developer / operator",
     "Qualified runtime; two disposable tenant sites; synthetic data only",
     "1) Run the fixture task for both sites. 2) Compare databases and site file namespaces. 3) Confirm the two-plus-one company layout and a Site B member session.",
     "Site A (two companies) and Site B (one company) run on separate databases and file namespaces; the Site B member can establish a local session.",
     "runtime/setup-tenant-fixtures; runtime/verify-tenant-fixtures", "#7;#8;#36;#54"),
    ("REC-009-AC2", 9, "acceptance criterion 2", "Gateway resolves the tenant site before session and company", 37,
     "Signed-in member of each tenant site",
     "Site A and Site B fixtures; trusted HTTPS gateway routing",
     "1) Call authenticated context on the Site A host. 2) Call authenticated context on the Site B host. 3) Confirm each response contains only that member's allowed companies.",
     "Site resolution precedes session/company resolution and each host returns only its own member's companies.",
     "runtime/gateway/default.conf; runtime/verify-tenant-fixtures", "#7;#8;#36;#54"),
    ("REC-009-AC3", 9, "acceptance criterion 3", "A Site A company UUID confers no access through Site B", 37,
     "Valid Site B member",
     "Site A and Site B fixtures; a known Site A company UUID",
     "1) Sign in on Site B. 2) Request context with the Site A company UUID through Site B. 3) Inspect the denial for any Site A data.",
     "The request is denied and exposes no Site A company, membership, capabilities or source records.",
     "runtime/verify-tenant-fixtures; smartstock/access.py", "#7;#8;#36;#54"),
    ("REC-009-AC4", 9, "acceptance criterion 4", "Unknown host cannot serve company context", 37,
     "Operator",
     "Provisioned Site A/Site B hosts; an unprovisioned host name",
     "1) Request company context through the unknown host. 2) Record the test commands and redacted results for both disposable sites.",
     "The unknown host is rejected at the site boundary and serves no company context; evidence is recorded for the Phase 03 handoff.",
     "runtime/gateway/default.conf; runtime/verify-tenant-fixtures", "#7;#8;#36;#54"),
    ("REC-010-AC1", 10, "acceptance criterion 1", "Receiving fixtures seed warehouses, receivers and a viewer", 40,
     "Developer / operator",
     "Site A fixtures from REC-008-AC1; first company with two physical warehouses",
     "1) Extend/run the Site A fixtures. 2) Inspect warehouse assignments and capabilities for both receivers and the viewer. 3) Confirm ownership alone grants no receiving capability.",
     "One receiver is assigned to the first warehouse only, a second to both, and a read-only viewer exists; receiving requires the explicit capability.",
     "runtime/setup-tenant-fixtures; smartstock/fixtures.py", "#7;#37;#36"),
    ("REC-010-AC2", 10, "acceptance criterion 2", "Shared receiving check follows warehouse assignment", 40,
     "Warehouse receiver (single- and dual-assignment)",
     "Receiving fixtures from REC-010-AC1",
     "1) Run the shared check for the first receiver against both warehouses. 2) Run it for the second receiver against both warehouses.",
     "The first receiver succeeds only for the first warehouse; the second succeeds for both, leaving both assignments available for shelf selection.",
     "smartstock/access.py; runtime/verify-receiving", "#7;#37;#36"),
    ("REC-010-AC3", 10, "acceptance criterion 3", "Receiving check denies viewer, revoked and cross-company records", 40,
     "Read-only viewer / revoked member / receiver of another company",
     "Receiving fixtures; warehouse and product UUIDs from a different company",
     "1) Run the check as viewer, inactive and revoked users. 2) Run it with another company's warehouse UUID and product UUID. 3) Confirm public UUIDs are the only selectors used.",
     "All are denied; no cross-company warehouse or product resolves inside the selected company.",
     "smartstock/access.py; runtime/verify-receiving", "#7;#37;#36;#54"),
    ("REC-010-AC4", 10, "acceptance criterion 4", "Shared SKU RAM-001 resolves per company to distinct Items", 40,
     "Catalog maintainer / receiver",
     "Both Site A companies seeded with visible SKU RAM-001",
     "1) Resolve RAM-001 in the first company. 2) Resolve RAM-001 in the second company. 3) Try each company's product UUID inside the other company.",
     "Each company resolves RAM-001 to its own public product UUID and distinct internal ERPNext Item; cross-company product UUIDs do not resolve.",
     "smartstock/fixtures.py; runtime/verify-receiving", "#7;#37;#38;#36"),
    ("REC-010-AC5", 10, "acceptance criterion 5", "Receiving check and product resolution covered by integration tests", 40,
     "Developer / reviewer",
     "Frappe integration test environment on the candidate; synthetic fixtures",
     "1) Run the Frappe integration tests for the shared check and product resolution. 2) Record fixture/test commands and redacted outcomes for Phase 03.",
     "Integration tests exercise the check and resolution end to end and the recorded outcomes match the acceptance criteria.",
     "runtime/verify-receiving; smartstock/test_receiving.py", "#7;#37;#36"),
    ("REC-011-AC1", 11, "acceptance criterion 1", "Posting identity is site-local and least-privilege", 40,
     "Operator / security reviewer",
     "Tenant fixtures; approved ERPNext stock operation defined",
     "1) Provision the fixture posting identity. 2) Inspect its ERPNext document permissions. 3) Confirm it has no browser sign-in and no API credentials.",
     "One site-local posting identity exists with only the permissions the approved stock operation needs and no interactive or API access.",
     "runtime/setup-tenant-fixtures; smartstock/fixtures.py", "#7;#10;#36;#54"),
    ("REC-011-AC2", 11, "acceptance criterion 2", "Elevated handoff only after the receiving check passes", 40,
     "Warehouse receiver (authorized and denied cases)",
     "Receiving check from #10; posting identity from REC-011-AC1",
     "1) Request the handoff for an authorized company/warehouse/product. 2) Request it for denied caller and target combinations.",
     "Authorized requests receive the handoff; denied operations cannot obtain an elevated posting context.",
     "smartstock/access.py; runtime/verify-receiving", "#7;#10;#36;#54"),
    ("REC-011-AC3", 11, "acceptance criterion 3", "Handoff preserves the signed-in actor beside the posting identity", 40,
     "Auditor / developer",
     "Frappe integration test environment; authorized receiver fixture",
     "1) Run the integration test for the handoff. 2) Verify the retained actor is the signed-in user and the posting identity is identified separately. 3) Verify the identity's access configuration.",
     "The handoff retains the real actor for audit, names the posting identity separately, and its configuration matches the least-privilege requirement.",
     "runtime/verify-receiving; smartstock/access.py", "#7;#10;#36;#54"),
    ("REC-011-AC4", 11, "acceptance criterion 4", "Phase 03 consumption of the handoff is documented", 40,
     "Phase 03 implementer",
     "Handoff contract from REC-011-AC2/AC3; operation reference defined",
     "1) Document how Phase 03 consumes the handoff. 2) Show how the real actor and operation reference link the SmartStock audit to the ERPNext document.",
     "The consumption contract is recorded; actual receipt submission and persisted audit verification remain Phase 03 scope, not claimed here.",
     "docs/plans/03-receipt-and-inventory-api.md; runtime/verify-receiving", "#7;#10;#36"),
]


def scenario_rows(trace_rows):
    """One scenario per capture ID plus the #7-#11 reconciliation rows.

    Verification stays "untested" for every row: captures are simulated
    states at CAPTURE_REVISION and candidate tests are area-level pointers,
    so neither establishes behaviour on BASELINE_CANDIDATE.
    """
    rows = []
    for row in trace_rows:
        anchor = row["requirement"].split("#")[-1]
        spec, adjacent = SPEC_BY_AREA[anchor]
        classification = row["baseline_classification"]
        priority = {"broken": "P0", "partially implemented": "P0",
                    "implemented but unverified": "P1", "not applicable": "P2"}[classification]
        expected = (f"The '{row['step']}' state is reached in {row['area']} and the control holds: "
                    f"{row['control']}. Security/integrity check: {row['security_or_integrity_review']}. "
                    f"Performance check: {row['performance_review']}.")
        if int(row["historical_overflow_count"]):
            expected += f" Historical captures overflowed in {row['historical_overflow_count']} of 3 viewports; re-check layout."
        if row["review_notes"]:
            expected += f" Historical review note: {row['review_notes']}"
        rows.append({
            "scenario_id": f"SCN-{row['id']}",
            "capture_id": row["id"],
            "source_ref": f"REQUIREMENTS_TRACEABILITY_MATRIX.csv:{row['id']}",
            "area": row["area"],
            "title": row["step"],
            "spec_issue": f"#{spec}",
            "actor": row["displayed_account"],
            "prerequisites": (f"Candidate {BASELINE_CANDIDATE}; capture revision {CAPTURE_REVISION} "
                              f"({row['capture_environment']}); route {row['route']}; permission boundary: "
                              f"{row['permission_boundary']}; displayed account is a sample caption, not proof "
                              f"of authority; synthetic seeded data only"),
            "steps": (f"1) Open {row['route']} as the actor on the candidate build. "
                      f"2) Navigate to {row['area']} and perform the actions that reach the '{row['step']}' state. "
                      f"3) Reload or re-read the resulting state and compare it with the expected outcome. "
                      f"4) Record evidence (environment, candidate revision, result) before changing verification_status."),
            "expected_outcome": expected,
            "evidence_type": EVIDENCE_BY_ENVIRONMENT[row["capture_environment"]]
                             + "; candidate endpoints/tests in the traceability matrix are pointers, not evidence for this row",
            "evidence_ref": f"SCREEN_REVIEW_MATRIX.csv:{row['id']}; {row['archive_paths']}",
            "implementation_status": classification,
            "verification_status": "untested",
            "priority": priority,
            "dependencies": ";".join(f"#{n}" for n in (36, *adjacent)),
        })
    for (scenario_id, issue, criterion, title, spec, actor, prerequisites,
         steps, expected, candidates, dependencies) in RECONCILIATION:
        for path in candidates.split("; "):
            if not (ROOT / path).exists():
                raise ValueError(path)
        rows.append({
            "scenario_id": scenario_id,
            "capture_id": "",
            "source_ref": f"GitHub issue #{issue} {criterion}",
            "area": "Tenant fixtures and receiving access (reconciliation #7-#11)",
            "title": title,
            "spec_issue": f"#{spec}",
            "actor": actor,
            "prerequisites": f"Candidate {BASELINE_CANDIDATE}; {prerequisites}",
            "steps": steps,
            "expected_outcome": expected,
            "evidence_type": "open issue acceptance criteria plus candidate code/scripts (not run for this register)",
            "evidence_ref": (f"https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/{issue} "
                             f"({criterion}); candidate: {candidates}"),
            "implementation_status": "implemented but unverified",
            "verification_status": "untested",
            "priority": "P0",
            "dependencies": dependencies,
        })
    ids = [row["scenario_id"] for row in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate scenario_id in register")
    return rows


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
    scenarios = scenario_rows(result)
    write_csv("REQUIREMENTS_TRACEABILITY_MATRIX.csv", result)
    write_csv("API_INVENTORY.csv", list(methods.values()))
    write_csv("SCHEMA_INVENTORY.csv", list(tables.values()))
    write_csv("SCENARIO_REGISTER.csv", scenarios)
    print(f"{len(result)} capture sets, {len(methods)} v1 methods, {len(tables)} SmartStock DocTypes, "
          f"{len(scenarios)} scenarios ({len(result)} captures + {len(scenarios) - len(result)} reconciliation)")


if __name__ == "__main__":
    main()
