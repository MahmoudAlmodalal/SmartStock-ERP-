"""Public approval RPC service with synthetic membership and site configuration."""
from types import SimpleNamespace as Row
from unittest.mock import patch

import pytest

from smartstock import approval_wiring as api
from smartstock.access import AccessError

COMPANY = "company-a"
BRANCH = "east"
BODY = dict(company_id=COMPANY, branch_id=BRANCH, operation="purchase_order",
            amount="150", currency="EUR", requester="buyer")


@pytest.fixture
def policy():
    users = {"manager": "Branch Manager", "supervisor": "Warehouse Supervisor", "buyer": "Purchaser"}
    rows = {
        "SmartStock Company Membership": [Row(name=k, company=COMPANY, user=k, role=v, active=1)
                                          for k, v in users.items()],
        "User": [Row(name=k, enabled=1) for k in users],
        "SmartStock Warehouse": [Row(name="warehouse-one")],
        "SmartStock Warehouse Assignment": [Row(membership=k, warehouse="warehouse-one") for k in users],
    }
    delegation = dict(branch_id=BRANCH, delegator="manager", delegate="supervisor",
                      operation="purchase_order", currency="EUR", max_amount="200",
                      starts_at="2025-01-01T00:00:00+00:00", ends_at="2099-12-31T00:00:00+00:00",
                      revoked=False)
    config = {
        "smartstock_branches": {COMPANY: {BRANCH: {"active": True, "warehouses": ["warehouse-one"]}}},
        "smartstock_approval_limits": {COMPANY: [
            dict(branch_id=BRANCH, role="Branch Manager", operation="purchase_order", currency="EUR", max_amount="500")
        ]},
        "smartstock_approval_delegations": {COMPANY: [delegation]},
    }
    access = Row(actor="supervisor", company_id=COMPANY)
    db = Row(get_value=lambda *args: 1, get_all=lambda dt, **kw: rows[dt])
    with patch.object(api, "require_company_access", return_value=access), patch.object(
        api, "frappe", Row(conf=config, db=db)
    ):
        yield access, rows, delegation, config


def test_delegation_applies_to_routing_and_check_only_with_current_assignment(policy):
    actor, rows, delegation, config = policy
    assert api.list_eligible_approvers(**BODY)["eligible_approvers"] == ["manager", "supervisor"]
    decision = api.check_approval(BODY)
    assert decision["allowed"] and decision["on_behalf_of"] == "manager"
    assert decision["effective_limit"] == "200"
    assert not api.check_approval(dict(BODY, amount="201"))["allowed"]
    assert not api.check_approval(dict(BODY, requester="supervisor"))["allowed"]
    assert not api.check_approval(dict(BODY, requester="manager"))["allowed"]
    rows["SmartStock Warehouse Assignment"].pop(1)
    assert not api.check_approval(BODY)["allowed"]
    actor.actor = "manager"
    assert api.check_approval(BODY)["allowed"]
    rows["SmartStock Warehouse"].clear()
    assert not api.check_approval(BODY)["allowed"]


@pytest.mark.parametrize("change", [
    {"revoked": True}, {"ends_at": "2025-02-01T00:00:00+00:00"}, {"currency": "USD"},
    {"starts_at": "2026-01-01"}, {"max_amount": "NaN"}, {"operation": "refund"},
])
def test_stale_or_wrong_delegation_denies(policy, change):
    policy[2].update(change)
    assert not api.check_approval(BODY)["allowed"]


def test_malformed_scope_never_becomes_company_wide(policy):
    actor, rows, delegation, config = policy
    actor.actor = "manager"
    config["smartstock_approval_limits"][COMPANY][0]["branch_id"] = []
    assert not api.check_approval(BODY)["allowed"]
    with pytest.raises(AccessError):
        api.check_approval(dict(BODY, branch_id=False))


def test_inactive_branch_blocks_company_wide_approver(policy):
    actor, rows, delegation, config = policy
    rows["SmartStock Company Membership"][0].role = "Owner"
    config["smartstock_approval_limits"][COMPANY][0]["role"] = "Owner"
    actor.actor = "manager"
    assert api.check_approval(BODY)["allowed"]
    config["smartstock_branches"][COMPANY][BRANCH]["active"] = False
    assert not api.check_approval(BODY)["allowed"]
    assert not api.list_eligible_approvers(**BODY)["eligible_approvers"]


@pytest.mark.parametrize("requester", ["manager ", "SUPERVISOR", "unknown"])
def test_invalid_requesters_cannot_supply_an_independent_identity(policy, requester):
    request = dict(BODY, requester=requester)
    assert not api.check_approval(request)["allowed"]
    assert not api.list_eligible_approvers(**request)["eligible_approvers"]
