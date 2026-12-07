"""Stub the parts of Frappe that the pure-rule tests import."""

import sys
from types import ModuleType

if "frappe" not in sys.modules:
    sys.modules["frappe"] = ModuleType("frappe")

import typing  # noqa: E402

if not hasattr(typing, "NotRequired"):  # the project targets Python 3.14
    typing.NotRequired = typing.Optional

import datetime  # noqa: E402

if not hasattr(datetime, "UTC"):
    datetime.UTC = datetime.timezone.utc

for name in ("frappe.model", "frappe.model.document"):
    module = sys.modules.setdefault(name, ModuleType(name))
sys.modules["frappe.model.document"].Document = object
