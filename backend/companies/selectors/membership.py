from ..models import Company, CompanyMembership, Role


def accessible(actor):
    return CompanyMembership.objects.filter(
        user=actor, user__is_active=True, is_active=True, company__is_active=True
    )


def company_list(actor):
    return accessible(actor).select_related("company").order_by("company__name", "pk")


def lock_accessible_company(actor, company_id):
    memberships = accessible(actor).filter(company_id=company_id)
    return (
        Company.objects.filter(pk__in=memberships.values("company_id"))
        .select_for_update()
        .first()
    )


def accessible_membership(actor, company_id):
    return (
        accessible(actor)
        .filter(company_id=company_id)
        .select_related("company")
        .first()
    )


def members_visible_to(actor, company_id, roles):
    permitted = accessible(actor).filter(company_id=company_id, role__in=roles)
    return (
        CompanyMembership.objects.filter(company_id__in=permitted.values("company_id"))
        .select_related("user")
        .order_by("user__email")
    )


def membership_for_id(company_id, membership_id):
    return CompanyMembership.objects.filter(
        company_id=company_id, pk=membership_id
    ).first()


def membership_exists(company_id, user):
    return CompanyMembership.objects.filter(company_id=company_id, user=user).exists()


def has_other_active_owner(member):
    return (
        CompanyMembership.objects.exclude(pk=member.pk)
        .filter(
            company_id=member.company_id,
            role=Role.OWNER,
            is_active=True,
            user__is_active=True,
        )
        .exists()
    )
