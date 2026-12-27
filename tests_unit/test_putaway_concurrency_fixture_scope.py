"""Check opt-in gates before a disposable put-away fixture can touch any records."""

from types import SimpleNamespace as Row
import unittest
from unittest.mock import Mock, patch

import conftest  # noqa: F401

from smartstock import putaway_concurrency_fixture as fixture


class PutawayConcurrencyFixtureScopeTests(unittest.TestCase):
    def test_coordinator_rejects_other_sites_and_disabled_test_mode_before_seed(self):
        seed = Mock()
        local = Row(site="production.example.invalid")
        config = {"allow_tests": True}
        with patch.object(fixture, "seed_putaway", seed), patch.object(
            fixture.frappe, "local", local, create=True
        ), patch.object(fixture.frappe, "conf", config, create=True):
            for other in ("production.example.invalid", "fixture-ci-a.smartstock.localhost"):
                local.site = other
                with self.assertRaisesRegex(RuntimeError, "dedicated disposable site"):
                    fixture.verify()
            local.site = fixture.SITE
            config["allow_tests"] = False
            with self.assertRaisesRegex(RuntimeError, "explicitly allow tests"):
                fixture.verify()
        seed.assert_not_called()

    def test_worker_rejects_another_site_before_initializing_frappe(self):
        init = Mock()
        with patch.object(fixture.frappe, "init", init, create=True):
            with self.assertRaisesRegex(RuntimeError, "outside the disposable"):
                fixture._attempt("production.example.invalid", ".", {}, {}, "actor", "ref", None)
        init.assert_not_called()

    def test_global_frappe_test_flag_is_restored_after_harness(self):
        scope = object()

        def fail_after_gate(value):
            self.assertIs(value, scope)
            self.assertTrue(fixture.frappe.in_test)
            raise RuntimeError("synthetic failure")

        with patch.object(fixture.frappe, "in_test", False, create=True), patch.object(
            fixture, "_scope", return_value=scope
        ), patch.object(fixture, "_verify", side_effect=fail_after_gate):
            with self.assertRaisesRegex(RuntimeError, "synthetic failure"):
                fixture.verify()
            self.assertFalse(fixture.frappe.in_test)

    def test_fixture_sign_in_refuses_other_users_and_sites_before_session_creation(self):
        local = Row(site=fixture.SITE)
        config = {"allow_tests": True}
        with patch.object(fixture.frappe, "local", local, create=True), patch.object(
            fixture.frappe, "conf", config, create=True
        ):
            with self.assertRaisesRegex(RuntimeError, "assigned disposable test actors"):
                fixture._signed_in_fixture_actor("Administrator")
            local.site = "fixture-ci-a.smartstock.localhost"
            with self.assertRaisesRegex(RuntimeError, "assigned disposable test actors"):
                fixture._signed_in_fixture_actor(fixture.SINGLE_RECEIVER)

    def test_split_check_rejects_another_site_before_invoking_fixture(self):
        call = Mock()
        with patch.object(fixture.frappe, "local", Row(site="fixture-ci-a.smartstock.localhost"), create=True), patch.object(
            fixture, "_verify_split", call
        ):
            with self.assertRaisesRegex(RuntimeError, "dedicated disposable site"):
                fixture.verify_split()
        call.assert_not_called()
