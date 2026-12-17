import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


class TestRuntimeDependencies(unittest.TestCase):
    def setUp(self):
        self.frappe = Mock()
        self.frappe.local.site = "fixture-qa-a.smartstock.localhost"
        self.frappe.db.sql.return_value = [(1,)]
        self.frappe.whitelist.return_value = lambda method: method
        modules = {
            "frappe": self.frappe,
            "frappe.core.doctype.scheduled_job_type.scheduled_job_type": Mock(),
            "frappe.utils.background_jobs": Mock(),
            "rq": Mock(),
        }
        with patch.dict(sys.modules, modules):
            runtime = runpy.run_path(str(Path(__file__).resolve().parents[1] / "smartstock/runtime.py"))
        self.verify = runtime["verify_dependencies"]
        self.jobs = {name: Mock() for name in ("short", "default", "long")}
        for job in self.jobs.values():
            job.get_status.return_value = "finished"
        self.frappe.enqueue.side_effect = lambda method, queue, **kwargs: self.jobs[queue]

    def test_private_checks_execute_for_the_selected_site_and_all_queues(self):
        self.jobs["short"].get_status.side_effect = ["started", "finished"]
        with patch("time.sleep"):
            self.assertEqual(self.verify(), {"database": True, "short": True, "default": True, "long": True})
        self.frappe.db.sql.assert_called_once_with("SELECT 1")
        self.frappe.whitelist.assert_called_once_with(allow_guest=True, methods=["GET"])
        calls = self.frappe.enqueue.call_args_list
        self.assertCountEqual([call.kwargs["queue"] for call in calls], self.jobs)
        for call in calls:
            call.args[0](call.kwargs["expected_site"])
        self.assertEqual(self.frappe.db.sql.call_count, 4)
        self.frappe.local.site = "fixture-qa-b.smartstock.localhost"
        with self.assertRaisesRegex(RuntimeError, "Database probe failed"):
            calls[0].args[0](calls[0].kwargs["expected_site"])
        self.assertEqual(self.frappe.db.sql.call_count, 4)

    def test_database_failure_prevents_queue_work(self):
        self.frappe.db.sql.return_value = [(0,)]
        with self.assertRaisesRegex(RuntimeError, "Database"):
            self.verify()
        self.frappe.enqueue.assert_not_called()

    def test_failed_worker_and_stalled_queue_cannot_pass(self):
        self.jobs["default"].get_status.return_value = "failed"
        with self.assertRaisesRegex(RuntimeError, "failed on the default"):
            self.verify()
        self.jobs["default"].get_status.return_value = "queued"
        with patch("time.monotonic", side_effect=[0, 31]), self.assertRaisesRegex(RuntimeError, "timed out"):
            self.verify()
