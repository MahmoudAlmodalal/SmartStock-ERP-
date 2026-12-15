import unittest

from smartstock.supplier_landed_cost import LandedCostCharge, LandedCostLot, LotCost, allocate_landed_cost, eligible_cost_minor, landed_cost_route


class TestLandedCost(unittest.TestCase):
    def setUp(self):
        self.lots = [LandedCostLot("receipt-1", 6, 60000), LandedCostLot("receipt-2", 4, 44000)]

    def test_material_receipt_and_no_stock_invoice_are_not_landed_cost_voucher_targets(self):
        scoped = {"submitted": True, "same_company": True}
        self.assertEqual(landed_cost_route("Stock Entry", **scoped, purpose="Material Receipt"), "requires_native_purchase_receipt_route")
        self.assertEqual(landed_cost_route("Purchase Invoice", **scoped, updates_stock=False), "requires_native_purchase_receipt_route")
        self.assertEqual(landed_cost_route("Purchase Receipt", **scoped), "candidate_needs_native_validation")
        self.assertEqual(landed_cost_route("Stock Entry", **scoped, purpose="Manufacture"), "candidate_needs_native_validation")
        self.assertEqual(landed_cost_route("Purchase Invoice", **scoped), "unverified_document")
        self.assertEqual(landed_cost_route("Purchase Receipt", submitted=True, same_company=False), "unverified_document")

    def test_decision_example_keeps_goods_and_allocated_freight_separate(self):
        expense = eligible_cost_minor([LandedCostCharge("freight-1", "freight", 6000)])
        costs = allocate_landed_cost(self.lots, expense, basis="quantity")
        self.assertEqual(costs, (LotCost("receipt-1", 60000, 3600), LotCost("receipt-2", 44000, 2400)))
        self.assertEqual([lot.inventory_minor for lot in costs], [63600, 46400])
        self.assertEqual(sum(lot.inventory_minor for lot in costs), 110000)
        self.assertEqual(costs, allocate_landed_cost(list(reversed(self.lots)), 6000, basis="quantity"))

    def test_value_weighting_differs_and_reconciles_the_same_total(self):
        costs = allocate_landed_cost(self.lots, 6000, basis="value")
        self.assertEqual([lot.allocated_minor for lot in costs], [3462, 2538])
        self.assertEqual(sum(lot.inventory_minor for lot in costs), 110000)

    def test_excludes_recoverable_tax_but_does_not_guess_or_duplicate_expenses(self):
        freight = LandedCostCharge("carrier-1:1", "freight", 4000)
        tax = LandedCostCharge("carrier-1:2", "recoverable_tax", 1200)
        customs = LandedCostCharge("customs-1:1", "customs", 2000)
        self.assertEqual(eligible_cost_minor([freight, tax, customs]), 6000)
        self.assertEqual(eligible_cost_minor([tax]), 0)
        for charges in ([freight, freight], [LandedCostCharge("other", "unknown", 200)],
                        [LandedCostCharge("other", "eligible_other", -100)]):
            with self.subTest(charges=charges), self.assertRaises(ValueError):
                eligible_cost_minor(charges)

    def test_rounding_assigns_residual_cent_by_largest_remainder_and_stable_name(self):
        lots = [LandedCostLot(key, units, 0) for key, units in [("C", 2), ("B", 2), ("A", 1)]]
        self.assertEqual([lot.allocated_minor for lot in allocate_landed_cost(lots, 1, basis="quantity")], [0, 1, 0])
        self.assertEqual([lot.allocated_minor for lot in allocate_landed_cost(lots, 0, basis="value")], [0, 0, 0])
        with self.assertRaises(ValueError):
            allocate_landed_cost(lots, 1, basis="value")

    def test_explicit_cannot_omit_lots_or_leak_money(self):
        self.assertEqual([lot.allocated_minor for lot in allocate_landed_cost(
            self.lots, 6000, basis="explicit", explicit={"receipt-1": 0, "receipt-2": 6000},
        )], [0, 6000])
        for allocation in ({"receipt-2": 6000}, {"receipt-1": -1, "receipt-2": 6001},
                           {"receipt-1": 1, "receipt-2": 6000}, {"receipt-1": True, "receipt-2": 5999}):
            with self.subTest(allocation=allocation), self.assertRaises(ValueError):
                allocate_landed_cost(self.lots, 6000, basis="explicit", explicit=allocation)

    def test_unverified_scope_and_ambiguous_amounts_fail_closed(self):
        for lots in ([], self.lots * 2, [LandedCostLot(" receipt", 1, 1)],
                     [LandedCostLot("receipt", 0, 1)], [LandedCostLot("receipt", 1, -1)]):
            with self.subTest(lots=lots), self.assertRaises(ValueError):
                allocate_landed_cost(lots, 1, basis="quantity")
        for cost in (-1, True, 1.0):
            with self.subTest(cost=cost), self.assertRaises(ValueError):
                allocate_landed_cost(self.lots, cost, basis="quantity")
        with self.assertRaises(ValueError):
            allocate_landed_cost(self.lots, 1, basis="value", explicit={})
