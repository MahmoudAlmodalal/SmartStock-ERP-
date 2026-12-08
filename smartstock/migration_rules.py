"""Preflight and manifest for the migration import. No Frappe here, so the rules run in plain unit tests.

The input is a synthetic or approved logical export as one JSON object with the lists
`users`, `companies`, `memberships`, `products` and `locations` (warehouses and their stock locations).
The layout is an assumption taken from docs/migration/doctype-mapping.md and is not yet checked
against a real export of the legacy database.
"""

import hashlib
import json
import re
import unicodedata
import uuid
from typing import Any

ROLES = ("Owner", "Administrator", "Warehouse Employee", "Viewer")
UNITS = ("pcs",)
SKU_LIMIT = 64
CODE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-_./]{0,31}$")
ABBR = re.compile(r"^[A-Za-z0-9]{2,5}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LISTS = ("users", "companies", "memberships", "products", "warehouses", "locations")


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


def preflight(export: Any) -> dict[str, Any]:
    """Return {ok, errors, counts, checksums}. Nothing is dropped silently: every problem is one reviewable error."""
    errors: list[dict[str, str]] = []

    def err(entity: str, ident: Any, code: str, message: str) -> None:
        errors.append({"entity": entity, "id": str(ident), "code": code, "message": message})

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
    emails: dict[str, str] = {}
    for u in data["users"]:
        email = u.get("email")
        if not isinstance(email, str) or not EMAIL.match(email.strip()):
            err("users", u.get("id"), "bad_email", "The email is not valid.")
        elif email.strip().lower() in emails:
            err("users", u.get("id"), "duplicate_email", "The email belongs to another user.")
        else:
            emails[email.strip().lower()] = u.get("id")
    for c in data["companies"]:
        if not isinstance(c.get("name"), str) or not c["name"].strip():
            err("companies", c.get("id"), "missing_name", "The company has no name.")
        if not isinstance(c.get("abbr"), str) or not ABBR.match(c["abbr"]):
            err("companies", c.get("id"), "bad_abbr", "The ERPNext company abbreviation needs 2 to 5 letters or digits.")

    pairs: set[tuple] = set()
    owners: dict[str, int] = {}
    for m in data["memberships"]:
        ident = f"{m.get('company_id')}/{m.get('user_id')}"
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
        if m.get("role") == "Owner" and m.get("active") is True:
            owners[m.get("company_id")] = owners.get(m.get("company_id"), 0) + 1
    for c in sorted(companies):
        if owners.get(c, 0) != 1:
            err("companies", c, "owner_count", f"A company needs exactly one active owner, found {owners.get(c, 0)}.")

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
    wh_company = {w.get("id"): w.get("company_id") for w in data["warehouses"]}
    for w in data["warehouses"]:
        if not isinstance(w.get("name"), str) or not 1 <= len(w["name"].strip()) <= 60:
            err("warehouses", w.get("id"), "bad_name", "The warehouse name needs 1 to 60 characters.")
        if w.get("company_id") not in companies:
            err("warehouses", w.get("id"), "tenant_mismatch", "The warehouse points to a company that is not in the export.")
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
            codes.add((loc.get("warehouse_id"), code.strip()))
    del product_ids

    counts: dict[str, dict[str, int]] = {}
    for c in sorted(companies):
        counts[c] = {
            "memberships": sum(1 for m in data["memberships"] if m.get("company_id") == c),
            "products": sum(1 for p in data["products"] if p.get("company_id") == c),
            "warehouses": sum(1 for w in data["warehouses"] if w.get("company_id") == c),
            "locations": sum(1 for loc in data["locations"] if loc.get("company_id") == c),
        }
    sums = {name: checksum(data[name]) for name in LISTS}
    return {"ok": not errors, "errors": errors, "counts": counts, "checksums": sums}
