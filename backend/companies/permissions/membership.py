from ..errors import CompanyError
from ..models import Role
from ..selectors.membership import (
    accessible_membership,
    lock_accessible_company,
    members_visible_to,
)

MANAGE = {"company.view", "company.update", "memberships.view", "memberships.manage"}
CAPABILITIES = {
    Role.OWNER: MANAGE | {"memberships.manage_owners"},
    Role.ADMIN: MANAGE,
    Role.WAREHOUSE: {"company.view"},
    Role.VIEWER: {"company.view"},
}


def authorize(actor, company_id, capability, *, lock=False):
    # Check authority in a fresh READ COMMITTED snapshot after acquiring the company lock.
    if lock and not lock_accessible_company(actor, company_id):
        raise CompanyError("permission_denied", 403)
    member = accessible_membership(actor, company_id)
    if not member or capability not in CAPABILITIES.get(member.role, ()):
        raise CompanyError("permission_denied", 403)
    return member


def member_list(actor, company_id):
    authorize(actor, company_id, "memberships.view")
    roles = [role for role, caps in CAPABILITIES.items() if "memberships.view" in caps]
    return members_visible_to(actor, company_id, roles)


def authorize_owner_change(caller, target, role):
    if role == Role.OWNER or (target and target.role == Role.OWNER):
        if "memberships.manage_owners" not in CAPABILITIES[caller.role]:
            raise CompanyError("permission_denied", 403)
