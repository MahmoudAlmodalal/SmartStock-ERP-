"""Preflight and manifest for the migration import. No Frappe here, so the rules run in plain unit tests.

The input is a synthetic or approved logical export as one JSON object with the lists
`users`, `companies`, `memberships`, `products` and `locations` (warehouses and their stock locations).
The layout is an assumption taken from docs/migration/doctype-mapping.md and is not yet checked
against a real export of the legacy database.
"""

import hashlib
import json
import math
import re
import unicodedata
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any

ROLES = ("Owner", "Administrator", "Warehouse Employee", "Viewer")
UNITS = ("pcs",)
SKU_LIMIT = 64
CODE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_./]{0,31}$")
ABBR = re.compile(r"^[A-Za-z0-9]{2,5}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LISTS = ("users", "companies", "memberships", "products", "warehouses", "locations")
OPENING_FIELDS = {"company_id", "product_id", "location_id", "quantity", "valuation_rate"}


class ExportFileError(ValueError):
    """The export could not be decoded without ambiguity."""


def _unique_members(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Repeated JSON key")
        result[key] = value
    return result


def _reject_constant(_value):
    raise ValueError("Non-finite JSON value")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("Non-finite JSON value")
    return number


def decode_export(raw: bytes) -> Any:
    """Read the same UTF-8 JSON in offline checks and the Frappe rehearsal."""
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_members,
                          parse_constant=_reject_constant, parse_float=_finite_float)
    except (ValueError, RecursionError):
        raise ExportFileError("Provide a UTF-8 JSON export with unique field names and finite numbers.") from None


def _target_name_key(name: str) -> str:
    return unicodedata.normalize("NFC", name.strip()).casefold()


def warehouse_label(warehouse: str, code: str | None = None) -> str:
    return warehouse.strip() if code is None else f"{warehouse.strip()} {code.strip()}"


def warehouse_document_name(label: str, company_abbr: str) -> str:
    return f"{label} - {company_abbr}"


def canonical_sku(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    sku = value.strip().upper()
    return sku if sku and len(sku) <= SKU_LIMIT else None


def _uuid(value: Any) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def checksum(rows: list[dict]) -> str:
    return hashlib.sha256(json.dumps(sorted(rows, key=lambda r: json.dumps(r, sort_keys=True)), sort_keys=True).encode()).hexdigest()


def opening_rate(value: Any) -> Decimal:
    try:
        rate = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("Invalid valuation rate.") from None
    if not rate.is_finite() or not 0 < rate < 1_000_000_000 or rate != rate.quantize(Decimal("0.01")):
        raise ValueError("Use a positive valuation rate with at most two decimals.")
    return rate


def preflight(export: Any) -> dict[str, Any]:
    """Return {ok, errors, counts, checksums}. Nothing is dropped silently: every problem is one reviewable error."""
    errors: list[dict[str, str | int]] = []

    def err(entity: str, ident: Any, code: str, message: str, *, row: int | None = None, first_row: int | None = None) -> None:
        detail: dict[str, str | int] = {"entity": entity, "id": str(ident), "code": code, "message": message}
        if row is not None:
            detail["row"] = row
        if first_row is not None:
            detail["first_row"] = first_row
        errors.append(detail)

    if not isinstance(export, dict):
        return {"ok": False, "errors": [{"entity": "export", "id": "", "code": "not_an_object", "message": "The export must be one JSON object."}], "counts": {}, "checksums": {}}
    data: dict[str, list[dict]] = {}
    for name in LISTS:
        rows = export.get(name, [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            err(name, "", "bad_list", f"{name} must be a list of objects.")
            rows = []
        data[name] = rows

    def unique(name: str, field: str, code: str) -> set[str]:
        seen: set[str] = set()
        for r in data[name]:
            v = r.get(field)
            if not _uuid(v):
                err(name, v, "bad_id", f"{field} must be a UUID.")
            elif v in seen:
                err(name, v, code, f"{field} is used twice.")
            else:
                seen.add(v)
        return seen

    users = unique("users", "id", "duplicate_id")
    companies = unique("companies", "id", "duplicate_id")
    warehouses = unique("warehouses", "id", "duplicate_id")
    wh_company = {w["id"]: w.get("company_id") for w in data["warehouses"] if _uuid(w.get("id"))}
    emails: dict[str, str] = {}
    disabled_users: set[str] = set()
    for u in data["users"]:
        enabled = u.get("enabled", True)
        if type(enabled) is not bool:
            err("users", u.get("id"), "bad_user_enabled", "The enabled field must be true or false.")
        elif not enabled and _uuid(u.get("id")):
            disabled_users.add(u["id"])
        email = u.get("email")
        if not isinstance(email, str) or not EMAIL.match(email.strip()):
            err("users", u.get("id"), "bad_email", "The email is not valid.")
        elif email.strip().lower() in emails:
            err("users", u.get("id"), "duplicate_email", "The email belongs to another user.")
        else:
            emails[email.strip().lower()] = u.get("id")
    active_companies: set[str] = set()
    seen_company_names: set[str] = set()
    seen_company_abbrs: set[str] = set()
    for c in data["companies"]:
        active = c.get("active", True)
        if type(active) is not bool:
            err("companies", c.get("id"), "bad_company_active", "The active field must be true or false.")
        elif active and _uuid(c.get("id")):
            active_companies.add(c["id"])
        name, abbreviation = c.get("name"), c.get("abbr")
        if not isinstance(name, str) or not name.strip():
            err("companies", c.get("id"), "missing_name", "The company has no name.")
        else:
            key = _target_name_key(name)
            if key in seen_company_names:
                err("companies", c.get("id"), "duplicate_company_name", "Each company must have a distinct ERPNext company name.")
            seen_company_names.add(key)
        if not isinstance(abbreviation, str) or not ABBR.fullmatch(abbreviation):
            err("companies", c.get("id"), "bad_abbr", "The ERPNext company abbreviation needs 2 to 5 letters or digits.")
        else:
            key = _target_name_key(abbreviation)
            if key in seen_company_abbrs:
                err("companies", c.get("id"), "duplicate_company_abbr", "Each company must have a distinct ERPNext abbreviation.")
            seen_company_abbrs.add(key)

    pairs: set[tuple] = set()
    owners: dict[str, list[str]] = {}
    for m in data["memberships"]:
        ident = f"{m.get('company_id')}/{m.get('user_id')}"
        if type(m.get("active", False)) is not bool:
            err("memberships", ident, "bad_membership_active", "The active field must be true or false.")
        if m.get("company_id") not in companies:
            err("memberships", ident, "unknown_company", "The membership points to a company that is not in the export.")
        if m.get("user_id") not in users:
            err("memberships", ident, "unknown_user", "The membership points to a user that is not in the export.")
        if m.get("role") not in ROLES:
            err("memberships", ident, "bad_role", "The role is not Owner, Administrator or Viewer.")
        key = (m.get("company_id"), m.get("user_id"))
        if key in pairs:
            err("memberships", ident, "duplicate_membership", "One membership per company and user.")
        pairs.add(key)
        assigned = m.get("warehouse_ids", [])
        if not isinstance(assigned, list):
            err("memberships", ident, "bad_warehouse_assignments", "Warehouse assignments must be a list of warehouse UUIDs.")
        else:
            assigned_ids: set[str] = set()
            for warehouse_id in assigned:
                if not _uuid(warehouse_id):
                    err("memberships", ident, "bad_assignment_warehouse_id", "A warehouse assignment needs a valid UUID.")
                    continue
                if warehouse_id in assigned_ids:
                    err("memberships", ident, "duplicate_warehouse_assignment", "A warehouse is assigned twice to this member.")
                    continue
                assigned_ids.add(warehouse_id)
                if warehouse_id not in warehouses:
                    err("memberships", ident, "unknown_assignment_warehouse", "The assigned warehouse is not in the export.")
                elif wh_company[warehouse_id] != m.get("company_id"):
                    err("memberships", ident, "warehouse_assignment_tenant_mismatch", "The assigned warehouse must belong to the member's company.")
        if m.get("role") == "Owner" and m.get("active") is True:
            owners.setdefault(m.get("company_id"), []).append(m.get("user_id"))
    for c in sorted(companies):
        active_owners = owners.get(c, [])
        if len(active_owners) != 1:
            err("companies", c, "owner_count", f"A company needs exactly one active owner, found {len(active_owners)}.")
        elif c in active_companies and active_owners[0] in disabled_users:
            err("companies", c, "owner_user_disabled", "An active company's owner must have an enabled account.")

    product_ids = unique("products", "id", "duplicate_id")
    skus: dict[tuple, str] = {}
    for p in data["products"]:
        pid = p.get("id")
        if p.get("company_id") not in companies:
            err("products", pid, "tenant_mismatch", "The product points to a company that is not in the export.")
        sku = canonical_sku(p.get("sku"))
        if sku is None:
            err("products", pid, "bad_sku", f"The SKU must have 1 to {SKU_LIMIT} characters after trimming.")
        else:
            if unicodedata.normalize("NFC", sku) != sku:
                err("products", pid, "sku_not_composed", "The SKU is not in composed Unicode form and would differ from its look-alike.")
            if (p.get("company_id"), sku) in skus:
                err("products", pid, "duplicate_sku", f"The SKU {sku} is used twice in this company, also after trimming and upper case.")
            skus[(p.get("company_id"), sku)] = pid
        if not isinstance(p.get("name"), str) or not 1 <= len(p["name"].strip()) <= 140:
            err("products", pid, "bad_name", "The product name needs 1 to 140 characters.")
        if p.get("unit") not in UNITS:
            err("products", pid, "bad_unit", "The unit is not an approved unit.")
    company_abbr = {c["id"]: c["abbr"] for c in data["companies"]
                    if _uuid(c.get("id")) and isinstance(c.get("abbr"), str) and ABBR.fullmatch(c["abbr"])}
    warehouse_names: dict[str, str] = {}
    target_names: set[str] = set()

    def reserve_warehouse_target(entity: str, ident: Any, label: str, company: str) -> None:
        if company not in company_abbr:
            return
        target = _target_name_key(warehouse_document_name(label, company_abbr[company]))
        if target in target_names:
            err(entity, ident, "duplicate_warehouse_target", "Two warehouses or shelves would use the same ERPNext name.")
        else:
            target_names.add(target)

    for w in data["warehouses"]:
        wid, company, name = w.get("id"), w.get("company_id"), w.get("name")
        valid_name = isinstance(name, str) and 1 <= len(name.strip()) <= 60
        if not valid_name:
            err("warehouses", wid, "bad_name", "The warehouse name needs 1 to 60 characters.")
        if company not in companies:
            err("warehouses", wid, "tenant_mismatch", "The warehouse points to a company that is not in the export.")
        elif valid_name and _uuid(wid):
            warehouse_names[wid] = name
            reserve_warehouse_target("warehouses", wid, warehouse_label(name), company)
    codes: set[tuple] = set()
    unique("locations", "id", "duplicate_id")
    for loc in data["locations"]:
        lid = loc.get("id")
        if loc.get("warehouse_id") not in warehouses:
            err("locations", lid, "unknown_warehouse", "The location points to a warehouse that is not in the export.")
        elif loc.get("company_id") != wh_company[loc["warehouse_id"]]:
            err("locations", lid, "tenant_mismatch", "The location and its warehouse belong to different companies.")
        code = loc.get("code")
        if not isinstance(code, str) or not CODE.match(code.strip()):
            err("locations", lid, "bad_code", "Use letters, digits and - . _ / up to 32 characters.")
        elif (loc.get("warehouse_id"), code.strip()) in codes:
            err("locations", lid, "duplicate_code", "The code is used twice in this warehouse.")
        else:
            wid = loc.get("warehouse_id")
            codes.add((wid, code.strip()))
            if wid in warehouse_names and loc.get("company_id") == wh_company[wid]:
                reserve_warehouse_target("locations", lid, warehouse_label(warehouse_names[wid], code), wh_company[wid])
    if "opening_stock" in export:
        stock = export["opening_stock"]
        if not isinstance(stock, list):
            err("opening_stock", "", "bad_list", "Opening stock must be a list of objects.")
            stock = []
        data["opening_stock"] = [row for row in stock if isinstance(row, dict)]
        location_company = {loc.get("id"): loc.get("company_id") for loc in data["locations"]}
        product_company = {product.get("id"): product.get("company_id") for product in data["products"]}
        unsupported_tracking = {
            p["id"] for p in data["products"] if _uuid(p.get("id")) and p.get("tracking", "none") != "none"
        }
        first_rows: dict[tuple[str, str], int] = {}
        for n, row in enumerate(stock, start=1):
            if not isinstance(row, dict):
                err("opening_stock", "", "bad_opening_stock_row", "Each opening stock record must be an object.", row=n)
                continue
            if row.keys() - OPENING_FIELDS:
                err("opening_stock", "", "unsupported_opening_fields",
                    "Opening stock accepts only company, product, shelf, quantity and value.", row=n)
            product, location = row.get("product_id"), row.get("location_id")
            if isinstance(product, str) and product in unsupported_tracking:
                err("opening_stock", "", "tracked_opening_product",
                    "A separate rehearsal is required to preserve serial or batch identities.", row=n)
            company, quantity = row.get("company_id"), row.get("quantity")
            key = (str(product), str(location))
            ident = "/".join(key)
            if not (_uuid(company) and _uuid(product) and _uuid(location) and product in product_ids and
                    product_company[product] == company == location_company.get(location)):
                err("opening_stock", ident, "tenant_mismatch", "The product and shelf must belong to this company.", row=n)
            first = first_rows.setdefault(key, n)
            if first != n:
                err("opening_stock", ident, "duplicate_opening_stock", "There must be one opening balance per product and shelf.",
                    row=n, first_row=first)
            if type(quantity) is not int or not 0 < quantity < 1_000_000_000:
                err("opening_stock", ident, "bad_quantity", "Use a positive whole quantity.", row=n)
            try:
                opening_rate(row.get("valuation_rate"))
            except ValueError as error:
                err("opening_stock", ident, "bad_valuation_rate", str(error), row=n)

    counts: dict[str, dict[str, int]] = {}
    for c in sorted(companies):
        counts[c] = {
            "memberships": sum(1 for m in data["memberships"] if m.get("company_id") == c),
            "products": sum(1 for p in data["products"] if p.get("company_id") == c),
            "warehouses": sum(1 for w in data["warehouses"] if w.get("company_id") == c),
            "locations": sum(1 for loc in data["locations"] if loc.get("company_id") == c),
        }
    sums = {name: checksum(rows) for name, rows in data.items()}
    return {"ok": not errors, "errors": errors, "counts": counts, "checksums": sums}
