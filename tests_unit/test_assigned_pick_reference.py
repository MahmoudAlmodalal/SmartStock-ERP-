import unittest

from smartstock.assigned_pick_reference import TTL_SECONDS, _available_record, _display, _key, _normalize
from smartstock.fixture_data import COMPANY_A, COMPANY_B


class TestAssignedPickReference(unittest.TestCase):
    def test_ascii_scan_and_manual_code_normalize_identically(self):
        code = "F3NWT76AJK2MQ"
        printed = _display(code)
        self.assertEqual(printed, "F3NW-T76A-JK2M-Q")
        for value in (code, printed, printed.lower(), " " + printed + " "):
            self.assertEqual(_normalize(value), code)
        for value in ("", "F3NW T76A JK2M Q", "F3NW-T76A-JK2M-0", None, "ß" * 13):
            self.assertIsNone(_normalize(value))

    def test_cache_key_and_expiry_are_scoped_to_company(self):
        key = _key(COMPANY_A, "F3NWT76AJK2MQ")
        self.assertNotEqual(key, _key(COMPANY_B, "F3NWT76AJK2MQ"))
        record = {"company": COMPANY_A, "order_id": "fixture-order", "expires_at": 1000 + TTL_SECONDS}
        self.assertTrue(_available_record(record, COMPANY_A, 1000))
        self.assertFalse(_available_record(record, COMPANY_B, 1000))
        self.assertFalse(_available_record(record, COMPANY_A, 1000 + TTL_SECONDS))
        self.assertFalse(_available_record({**record, "expires_at": str(1000 + TTL_SECONDS)}, COMPANY_A, 1000))
