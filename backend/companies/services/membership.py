from django.db import transaction

from ..errors import CompanyError
from ..models import CompanyMembership, Role
from ..models.membership import state
from ..permissions.membership import authorize, authorize_owner_change
from ..selectors.account import lock_active_user_by_email, lock_active_user_by_id
from ..selectors.membership import (
    has_other_active_owner,
    membership_exists,
    membership_for_id,
)
from ..validators.inputs import clean_email
from . import audit


def active_user(email):
    user = lock_active_user_by_email(clean_email(email))
    if not user:
        raise CompanyError("account_unavailable", 400)
    return user


@transaction.atomic
def mutate(actor, company_id, action, *, membership_id=None, role=None, email=None):
    caller = authorize(actor, company_id, "memberships.manage", lock=True)
    if action in ("add", "change-role") and role not in Role.values:
        raise CompanyError("validation_error", 400)
    target = None
    if action != "add":
        target = membership_for_id(company_id, membership_id)
        if not target:
            raise CompanyError("membership_not_found", 404)
    authorize_owner_change(caller, target, role)
    if action == "add":
        user = active_user(email)
        if membership_exists(company_id, user):
            raise CompanyError("duplicate_membership", 409)
        target = CompanyMembership.objects.create(
            company_id=company_id, user=user, role=role
        )
        before = {}
    else:
        before = state(target)
        if action == "change-role":
            target.role = role
        elif action in ("deactivate", "reactivate"):
            target.is_active = action == "reactivate"
        else:
            raise CompanyError("validation_error", 400)
        if before == state(target):
            return target
        if target.is_active and not lock_active_user_by_id(target.user_id):
            raise CompanyError("account_unavailable", 400)
        if before == {
            "role": Role.OWNER,
            "is_active": True,
        } and not has_other_active_owner(target):
            raise CompanyError("last_owner_required", 409)
        target.save(update_fields=["role", "is_active", "updated_at"])
    audit.record(
        caller.company, f"membership.{action}", target.pk, before, state(target), actor
    )
    return target
