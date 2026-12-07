import pytest
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError

from accounts.models import User
from companies.models import AuditEvent, CompanyMembership
from tests.factories.company import new_company, user

pytestmark = pytest.mark.django_db


def test_database_guards():
    owner, spare = user("owner"), user("spare")
    key = new_company(owner, "A").pk
    member = CompanyMembership.objects.get()
    with pytest.raises(IntegrityError), transaction.atomic():
        AuditEvent.objects.all().update(source="changed")
    with pytest.raises(IntegrityError), transaction.atomic():
        AuditEvent.objects.all().delete()
    assert (
        AuditEvent.objects.filter(
            source="bootstrap_company", operator="test operator", actor=None
        ).count()
        == 2
    )
    for fields in [
        {"user": spare},
        {"company": new_company(spare, "A")},
        {"role": "unsupported"},
    ]:
        with pytest.raises(IntegrityError), transaction.atomic():
            CompanyMembership.objects.filter(pk=member.pk).update(**fields)
    with pytest.raises(IntegrityError), transaction.atomic():
        CompanyMembership.objects.create(company_id=key, user=owner, role="viewer")
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.filter(pk=owner.pk).update(is_active=False)
    with pytest.raises(ProtectedError):
        owner.delete()
