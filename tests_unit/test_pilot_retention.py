import unittest

from smartstock.pilot_retention import evaluate_retention


def qualifying_retention():
    return {"written_buyer_decision": "accepted", "conversion_anchor_verified": True,
            "exit_notice_before_window_end": False, "continuous_coverage_verified": True, "service_stopped_inside_window": False,
            "payment": {"recurring_cents": 6400, "applied_credit_cents": 4900, "cleared_new_funds_cents": 1500,
                        "ledger_and_receipt_verified": True, "first_positive_recurring_period_matched": True,
                        "cleared_within_due_window": True},
            "use": {"observed_through_day": 30, "register_complete_through_day": True, "independent_counts_reproduced": True,
                    "jobs": [{"job_key": key, "day": day, "workflow": workflow, "qualifying": True}
                             for key, day, workflow in (("a", 1, "stocked"), ("b", 8, "build"), ("c", 15, "stocked"), ("d", 24, "build"))]}}


class TestPilotRetention(unittest.TestCase):
    def test_first_dispatch_in_final_seven_days_qualifies_with_actual_new_funds(self):
        result = evaluate_retention(qualifying_retention())
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["continued_use"]["interval_counts"]["24-30"], {"stocked": 0, "build": 1})

    def test_split_dispatch_from_day_22_cannot_rescue_final_week(self):
        data = qualifying_retention()
        last = data["use"]["jobs"][-1]
        last["day"] = 22
        data["use"]["jobs"].extend([{**last, "day": 27}, {**last, "day": 30, "job_key": "rehearsal", "qualifying": False},
                                    {**last, "day": 31, "job_key": "after-window"}])
        result = evaluate_retention(data)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["continued_use"]["verified_empty_intervals"], ["24-30"])
        self.assertEqual(result["continued_use"]["interval_counts"]["22-30"], {"stocked": 0, "build": 1})

    def test_credit_only_is_pending_and_late_recovery_does_not_reset_clock(self):
        data = qualifying_retention()
        data["payment"].update(applied_credit_cents=6400, cleared_new_funds_cents=0)
        self.assertEqual(evaluate_retention(data)["status"], "pending")
        data["payment"].update(applied_credit_cents=0, cleared_new_funds_cents=6400, cleared_within_due_window=False)
        result = evaluate_retention(data)
        self.assertEqual(result["payment"], {"status": "failed", "credit_only": False, "later_recovery": True})
        self.assertEqual(result["continued_use"]["status"], "verified")

    def test_cleared_money_without_the_first_positive_period_does_not_prove_payment(self):
        data = qualifying_retention()
        payment = data["payment"]
        del payment["first_positive_recurring_period_matched"]
        self.assertEqual(evaluate_retention(data)["payment"]["status"], "pending")
        payment["first_positive_recurring_period_matched"] = False
        self.assertEqual(evaluate_retention(data)["status"], "pending")
        payment.update(first_positive_recurring_period_matched=True, recurring_cents=0, applied_credit_cents=0, cleared_new_funds_cents=0)
        self.assertEqual(evaluate_retention(data)["payment"], {"status": "pending", "credit_only": False, "later_recovery": False})

    def test_unknown_register_or_anchor_are_pending_but_confirmed_early_exit_still_fails(self):
        data = qualifying_retention()
        data["conversion_anchor_verified"] = False
        data["use"]["independent_counts_reproduced"] = False
        self.assertEqual(evaluate_retention(data)["status"], "pending")
        data["exit_notice_before_window_end"] = True
        self.assertEqual(evaluate_retention(data)["failures"], ["continuity"])

    def test_empty_completed_interval_can_fail_before_end_without_guessing_remaining_days(self):
        data = qualifying_retention()
        data["use"].update(observed_through_day=7, jobs=[])
        self.assertEqual(evaluate_retention(data)["continued_use"]["verified_empty_intervals"], ["1-7"])

    def test_buyer_refusal_before_conversion_leaves_downstream_stages_inapplicable(self):
        result = evaluate_retention({"written_buyer_decision": "declined"})
        self.assertEqual(result["failures"], ["buyer_declined"])
        self.assertEqual((result["payment"]["status"], result["continued_use"]["status"], result["continuity"]),
                         ("not_applicable", "not_applicable", "not_applicable"))
