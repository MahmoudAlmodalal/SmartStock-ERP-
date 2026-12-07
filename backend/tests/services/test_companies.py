from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections

from companies.models import Company, CompanyMembership
from companies.services import CompanyError, bootstrap, mutate
from tests.factories.company import new_company, user

pytestmark = pytest.mark.django_db


def test_bootstrap_and_membership_atomicity():
    owner, spare = user("owner"), user("spare")
    key = uuid4()
    with (
        patch("companies.services.audit.record", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        bootstrap(key, "A", owner.email, "operator")
    assert not Company.objects.exists()
    call_command(
        "bootstrap_company",
        id=key,
        name="A",
        owner_email=owner.email,
        operator="operator",
    )
    with pytest.raises(CommandError, match="company_id_in_use"):
        call_command(
            "bootstrap_company",
            id=key,
            name="A",
            owner_email=spare.email,
            operator="retry",
        )
    with (
        patch("companies.services.audit.record", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        mutate(owner, key, "add", email=spare.email, role="viewer")
    assert CompanyMembership.objects.filter(company_id=key).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_owner_demotions():
    first, second = user("first"), user("second")
    company = new_company(first, "A")
    one = CompanyMembership.objects.get(company=company)
    two = mutate(first, company.pk, "add", email=second.email, role="owner")
    barrier = Barrier(2)

    def demote(pair):
        actor, member = pair
        try:
            barrier.wait(timeout=5)
            mutate(
                actor, company.pk, "change-role", membership_id=member.pk, role="viewer"
            )
            return "changed"
        except CompanyError as exc:
            return exc.code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(demote, [(first, one), (second, two)])) == [
            "changed",
            "last_owner_required",
        ]
    assert (
        CompanyMembership.objects.filter(
            company=company, role="owner", is_active=True, user__is_active=True
        ).count()
        == 1
    )
