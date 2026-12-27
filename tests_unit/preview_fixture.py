"""Load a fresh preview adapter without replacing other tests' Frappe modules."""

import importlib.util
import sys
from unittest.mock import patch

import smartstock


def load_adapter(frappe, registry):
    spec = importlib.util.find_spec("smartstock.api.preview")
    preview = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"frappe": frappe}), patch.object(
        smartstock, "handler_registry", registry, create=True
    ):
        spec.loader.exec_module(preview)
    return preview
