"""Stub the parts of Frappe that the pure-rule tests import."""

import sys
from types import ModuleType

if "frappe" not in sys.modules:
    sys.modules["frappe"] = ModuleType("frappe")

import typing  # noqa: E402

if not hasattr(typing, "NotRequired"):  # the project targets Python 3.14
    typing.NotRequired = typing.Optional
