"""Provision a small, fixed operator roster on a disposable pilot fixture only."""

import hashlib
import hmac
import os
import re
from collections import Counter

from smartstock.fixture_data import COMPANY_A, WAREHOUSE_A1
from smartstock.pilot_workload_posting import _guard, _lock_fixture_company

ROSTER_KEY = "smartstock_perf_operator_roster_v1"
LOGIN_PATTERN = r"fixture-pilot-operator-(?:0[1-9]|10)@smartstock\.example\.com"
MANAGER = "Administrator"
ASSOCIATE = "Warehouse Employee"


def operator_roster():
    """Three measured actors can handle orders; seven background actors cannot."""
    return tuple((f"fixture-pilot-operator-{index:02d}@smartstock.example.com",
                  MANAGER if index < 4 else ASSOCIATE) for index in range(1, 11))


def _secret(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("Supply a private fixture operator seed through the environment.")
    return bytes.fromhex(value)


def _password(seed, login):
    if not re.fullmatch(LOGIN_PATTERN, login):
        raise ValueError("Expected an exact synthetic operator login.")
    digest = hmac.new(seed, login.encode("ascii"), hashlib.sha256).hexdigest()
    return f"Fx!{digest}"


def _preflight(frappe, seed, roster):
    db = frappe.db
    fingerprint = hashlib.sha256(frappe.local.site.encode("ascii") + b"\0" + seed).hexdigest()
    marker = db.get_value("DefaultValue", {"parent": "__default", "defkey": ROSTER_KEY},
                          "defvalue", cache=False, for_update=True)
    if marker is not None and not hmac.compare_digest(marker, fingerprint):
        raise ValueError("The operator seed differs from the pinned fixture; use a fresh disposable site.")
    logins = [login for login, _ in roster]
    users = frappe.get_all("User", filters={"name": ["in", logins]}, fields=["name", "user_type", "enabled"])
    memberships = frappe.get_all("SmartStock Company Membership", filters={"user": ["in", logins]},
                                 fields=["name", "user", "company", "role", "can_receive", "active"])
    if marker is None:
        if users or memberships:
            raise ValueError("Unmarked synthetic operator records already exist; use a fresh disposable site.")
        db.set_default(ROSTER_KEY, fingerprint)
        return False
    if Counter(user.name for user in users) != Counter(logins) or any(
        user.user_type != "Website User" or user.enabled != 1 for user in users
    ):
        raise ValueError("The fixture operator account roster does not match its pinned state.")
    observed = Counter((m.user, m.company, m.role, m.can_receive, m.active) for m in memberships)
    expected = Counter((login, COMPANY_A, role, 1, 1) for login, role in roster)
    if observed != expected:
        raise ValueError("The fixture operator memberships no longer match the pinned roles.")
    names = [m.name for m in memberships]
    rows = frappe.get_all("SmartStock Warehouse Assignment", filters={"membership": ["in", names]},
                          fields=["membership", "warehouse"])
    if Counter((row.membership, row.warehouse) for row in rows) != Counter((name, WAREHOUSE_A1) for name in names):
        raise ValueError("The fixture operator warehouse assignments no longer match the pinned site.")
    return True


def seed():
    """Bench only. Emits counts, never credentials, and does not send invitations."""
    import frappe

    _guard(frappe.local.site, frappe.conf.get("allow_tests"), frappe.conf.get("smartstock_perf_fixture"))
    if frappe.conf.get("smartstock_perf_operator_setup") not in (1, True):
        raise ValueError("Enable synthetic operator provisioning only on a disposable performance fixture.")
    secret = _secret(os.environ.get("SMARTSTOCK_PILOT_OPERATOR_SEED"))
    roster = operator_roster()
    db = frappe.db
    try:
        _lock_fixture_company(db)
        if not db.exists("SmartStock Warehouse", {"name": WAREHOUSE_A1, "company": COMPANY_A, "active": 1}):
            raise ValueError("The synthetic operator warehouse is missing.")
        existing = _preflight(frappe, secret, roster)
        if not existing:
            from smartstock.fixtures import _record, _user

            for login, role in roster:
                _user(login, enabled=True, password=_password(secret, login))
                membership = _record("SmartStock Company Membership", {"company": COMPANY_A, "user": login},
                                     role=role, active=1, can_receive=1)
                _record("SmartStock Warehouse Assignment", {"membership": membership, "warehouse": WAREHOUSE_A1})
            if not _preflight(frappe, secret, roster):
                raise ValueError("The fixture operator roster was not persisted exactly.")
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {"synthetic_operators": len(roster), "timed_role_count": 3, "replayed": existing}


def verify_seed():
    """Prove exact account count and safe reuse on a fresh disposable CI fixture."""
    expected = {"synthetic_operators": 10, "timed_role_count": 3}
    if seed() != {**expected, "replayed": False}:
        raise ValueError("Expected ten fresh synthetic operators on this disposable fixture.")
    if seed() != {**expected, "replayed": True}:
        raise ValueError("Expected the exact synthetic operator roster on replay.")
    print("PASS disposable pilot operators: ten distinct accounts, three timed roles, exact replay")
