"""Unit tests for smartstock.config_file_wiring (#35)."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from smartstock.config_file_wiring import ConfigFileError, ConfigFileLoader


class ConfigFileLoaderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "site.json")

    def _write(self, text):
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def test_loads_valid_config_and_is_callable(self):
        self._write(json.dumps({"smartstock_host_main": {"enabled": True}}))
        loader = ConfigFileLoader(self.path)
        self.assertEqual(loader(), {"smartstock_host_main": {"enabled": True}})
        self.assertEqual(loader.status()["loads"], 1)
        self.assertEqual(loader.status()["last_key_count"], 1)
        self.assertTrue(loader.status()["human_acceptance_required"])
        self.assertNotIn(self.path, json.dumps(loader.status()))

    def test_returned_config_is_a_deep_copy_and_reread(self):
        self._write(json.dumps({"smartstock_a": {"x": [1]}}))
        loader = ConfigFileLoader(self.path)
        first = loader.load()
        first["smartstock_a"]["x"].append(2)
        self._write(json.dumps({"smartstock_a": {"x": [9]}}))
        self.assertEqual(loader.load(), {"smartstock_a": {"x": [9]}})

    def test_relative_or_missing_path_refused(self):
        for bad in ("site.json", "", None, 42):
            with self.assertRaises(ConfigFileError):
                ConfigFileLoader(bad)
        loader = ConfigFileLoader(os.path.join(self._tmp.name, "nope.json"))
        with self.assertRaises(ConfigFileError) as ctx:
            loader.load()
        self.assertEqual(ctx.exception.code, "config_file_unavailable")
        self.assertEqual(loader.status()["failures"], 1)

    def test_symlink_and_directory_refused(self):
        self._write("{}")
        link = os.path.join(self._tmp.name, "link.json")
        os.symlink(self.path, link)
        with self.assertRaises(ConfigFileError):
            ConfigFileLoader(link).load()
        with self.assertRaises(ConfigFileError):
            ConfigFileLoader(self._tmp.name).load()

    def test_size_cap_enforced_and_limit_validated(self):
        self._write(json.dumps({"smartstock_a": "x" * 100}))
        with self.assertRaises(ConfigFileError) as ctx:
            ConfigFileLoader(self.path, max_bytes=10).load()
        self.assertEqual(ctx.exception.code, "config_file_too_large")
        for bad in (0, -1, True, 2 * 1024 * 1024, "10"):
            with self.assertRaises(ConfigFileError):
                ConfigFileLoader(self.path, max_bytes=bad)

    def test_invalid_json_shapes_refused(self):
        for text in ("not json", "[1,2]", '"x"', "42", '{"smartstock_a": NaN}'):
            self._write(text)
            with self.assertRaises(ConfigFileError):
                ConfigFileLoader(self.path).load()

    def test_duplicate_keys_refused_at_any_level(self):
        self._write('{"smartstock_a": 1, "smartstock_a": 2}')
        with self.assertRaises(ConfigFileError) as ctx:
            ConfigFileLoader(self.path).load()
        self.assertEqual(ctx.exception.code, "config_file_duplicate_key")
        self._write('{"smartstock_a": {"x": 1, "x": 2}}')
        with self.assertRaises(ConfigFileError):
            ConfigFileLoader(self.path).load()

    def test_foreign_top_level_keys_refused(self):
        for payload in ({"other": {}}, {"smartstock_": {}}, {"Smartstock_a": {}}):
            self._write(json.dumps(payload))
            with self.assertRaises(ConfigFileError) as ctx:
                ConfigFileLoader(self.path).load()
            self.assertEqual(ctx.exception.code, "config_file_keys_invalid")

    def test_non_utf8_refused_without_leaking_content(self):
        with open(self.path, "wb") as fh:
            fh.write(b'{"smartstock_a": "\xffsecret"}')
        with self.assertRaises(ConfigFileError) as ctx:
            ConfigFileLoader(self.path).load()
        self.assertNotIn("secret", str(ctx.exception))
        self.assertNotIn(self.path, str(ctx.exception))

    def test_from_environment_allowlisted_var_only(self):
        self._write(json.dumps({"smartstock_a": {}}))
        loader = ConfigFileLoader.from_environment(
            {"SMARTSTOCK_CONFIG_FILE": self.path, "OTHER": "/etc/passwd"})
        self.assertEqual(loader.load(), {"smartstock_a": {}})
        with self.assertRaises(ConfigFileError):
            ConfigFileLoader.from_environment({})
        with self.assertRaises(ConfigFileError):
            ConfigFileLoader.from_environment("not-a-mapping")

    def test_numeric_overflow_refused_not_infinity(self):
        self._write('{"smartstock_a": 1e999}')
        loader = ConfigFileLoader(self.path)
        with self.assertRaises(ConfigFileError) as ctx:
            loader.load()
        self.assertEqual(ctx.exception.code, "config_file_invalid")
        self.assertEqual(loader.status()["failures"], 1)

    def test_deep_nesting_coded_error_not_recursion(self):
        self._write('{"smartstock_a": ' + "[" * 600 + "]" * 600 + "}")
        loader = ConfigFileLoader(self.path)
        with self.assertRaises(ConfigFileError) as ctx:
            loader.load()
        self.assertEqual(ctx.exception.code, "config_file_invalid")
        self.assertEqual(loader.status()["failures"], 1)

    def test_fifo_refused_without_blocking(self):
        fifo = os.path.join(os.path.dirname(self.path), "config.fifo")
        os.mkfifo(fifo)
        with self.assertRaises(ConfigFileError):
            ConfigFileLoader(fifo).load()


if __name__ == "__main__":
    unittest.main()
