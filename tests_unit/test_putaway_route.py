import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import putaway_route as route
from smartstock.access import AccessError


LOCATION = "a0000000-0000-4000-8003-000000000001"
HOLD = "North Receiving Incoming Hold - SSA"
PARENT = "North Receiving - SSA"
SHELF = "North Receiving A-01 - SSA"


class TestPutAwayRoute(unittest.TestCase):
    def setUp(self):
        self.access = Row(company_id="smartstock-a", erpnext_company="Native A", warehouse_id="public-warehouse", erpnext_warehouse=PARENT)
        self.location = Row(name=LOCATION, active=1, erpnext_warehouse=SHELF)
        self.rows = {
            PARENT: Row(name=PARENT, warehouse_name="North Receiving", parent_warehouse="root", disabled=0, is_group=1),
            HOLD: Row(name=HOLD, warehouse_name="North Receiving Incoming Hold", parent_warehouse=PARENT, disabled=0, is_group=0),
            SHELF: Row(name=SHELF, warehouse_name="North Receiving A-01", parent_warehouse=PARENT, disabled=0, is_group=0),
        }
        self.conf = {route.ROUTE_PROFILE: {"smartstock-a": {"public-warehouse": HOLD}}}
        db = Mock()
        db.get_value.side_effect = self.read
        db.exists.return_value = False
        self.db = db
        for shim in (patch.object(route.frappe, "conf", self.conf, create=True),
                     patch.object(route.frappe, "db", db, create=True)):
            shim.start()
            self.addCleanup(shim.stop)
        auth = patch.object(route, "authorize_receiving", return_value=self.access)
        self.authorize = auth.start()
        self.addCleanup(auth.stop)

    def read(self, kind, filters, _fields, **_kw):
        if kind == "SmartStock Location":
            return self.location if filters == {"name": LOCATION, "warehouse": "public-warehouse"} else None
        if kind == "Warehouse" and filters["company"] == "Native A":
            return self.rows.get(filters["name"])
        return None

    def resolve(self):
        return route.resolve_putaway_route("public-company", "public-warehouse", "product", LOCATION)

    def refused(self):
        with self.assertRaises(AccessError) as refused:
            self.resolve()
        self.assertEqual(refused.exception.code, "putaway_route_unavailable")

    def test_only_server_configured_hold_and_assigned_public_shelf_resolve(self):
        self.assertEqual(self.resolve(), route.PutAwayRoute(self.access, HOLD, LOCATION, SHELF))
        self.authorize.assert_called_once_with("public-company", "public-warehouse", "product")
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_default_off_and_unauthorized_access_make_no_route_reads(self):
        self.conf.clear()
        self.refused()
        self.db.get_value.assert_not_called()
        self.authorize.side_effect = AccessError("permission_denied", 403, "Forbidden")
        with self.assertRaises(AccessError) as refused:
            self.resolve()
        self.assertEqual(refused.exception.code, "permission_denied")
        self.db.get_value.assert_not_called()

    def test_an_inactive_shelf_or_aliased_native_name_cannot_resolve(self):
        self.location.active = 0
        self.refused()
        self.location.active = 1
        self.rows[HOLD].name = HOLD.lower()
        self.refused()

    def test_a_mapped_native_hold_is_never_treated_as_incoming(self):
        for kind in ("SmartStock Location", "SmartStock Warehouse"):
            self.db.exists.side_effect = lambda dt, _q, candidate=kind: dt == candidate
            with self.subTest(kind=kind):
                self.refused()

    def test_rejects_wrong_company_or_parent_disabled_or_non_hold_warehouses(self):
        self.access.erpnext_company = "Native B"
        self.refused()
        self.access.erpnext_company = "Native A"
        for where, field, bad in (
            (HOLD, "parent_warehouse", "South"), (HOLD, "warehouse_name", "SmartStock Staging"),
            (HOLD, "warehouse_name", "SmartStock Returns Quarantine"), (HOLD, "disabled", 1),
            (HOLD, "is_group", 1), (SHELF, "parent_warehouse", "South"), (PARENT, "is_group", 0),
        ):
            with self.subTest(where=where, field=field, bad=bad):
                row = self.rows[where]
                original = getattr(row, field)
                setattr(row, field, bad)
                self.refused()
                setattr(row, field, original)
