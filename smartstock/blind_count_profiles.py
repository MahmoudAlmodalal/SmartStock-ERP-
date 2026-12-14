"""Opt-in and role checks shared by the workspace and selected-company navigation."""

import frappe

REHEARSAL_PROFILE = "smartstock_blind_count_rehearsal"
WORKSPACE_PROFILE = "smartstock_blind_count_workspace"
REVIEWER_ROLES = frozenset({"Owner", "Administrator"})
COUNTER_ROLES = REVIEWER_ROLES | {"Warehouse Employee"}


def enabled_for_company(profile_key: str, company_id: str) -> bool:
    profile = frappe.conf.get(profile_key)
    return isinstance(profile, dict) and profile.get(company_id) is True


def workspace_enabled(company_id: str, role: str) -> bool:
    return (
        role in COUNTER_ROLES
        and enabled_for_company(REHEARSAL_PROFILE, company_id)
        and enabled_for_company(WORKSPACE_PROFILE, company_id)
    )
