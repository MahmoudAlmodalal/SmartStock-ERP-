from django.db import transaction

from ..errors import CompanyError
from ..models import Company, CompanyMembership, Role
from ..models.membership import state
from ..permissions.membership import authorize
from ..validators.inputs import clean_text
from . import audit
from .membership import active_user


@transaction.atomic
def bootstrap(company_id, name, email, operator):
    operator = clean_text(operator, 200)
    name = clean_text(name, 200)
    user = active_user(email)
    company, created = Company.objects.get_or_create(
        pk=company_id, defaults={"name": name}
    )
    if not created:
        raise CompanyError("company_id_in_use", 409)
    member = CompanyMembership.objects.create(
        company=company, user=user, role=Role.OWNER
    )
    audit.record(
        company,
        "company.create",
        company.pk,
        {},
        {"name": name, "is_active": True},
        operator=operator,
    )
    audit.record(
        company, "membership.add", member.pk, {}, state(member), operator=operator
    )
    return company


@transaction.atomic
def rename(actor, company_id, name):
    company = authorize(actor, company_id, "company.update", lock=True).company
    name = clean_text(name, 200)
    if name != company.name:
        before = {"name": company.name}
        company.name = name
        company.save(update_fields=["name", "updated_at"])
        audit.record(
            company, "company.update", company.pk, before, {"name": name}, actor
        )
