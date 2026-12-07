"""Stub Frappe and add Python 3.11+ names so the rule tests run on older Pythons."""

import datetime
import sys
import typing
from types import ModuleType

sys.modules.setdefault("frappe", ModuleType("frappe"))
for name in ("frappe.model", "frappe.model.document"):
    sys.modules.setdefault(name, ModuleType(name))
sys.modules["frappe.model.document"].Document = object

# The project targets Python 3.14. These shims only matter on older interpreters.
if not hasattr(typing, "NotRequired"):
    setattr(typing, "NotRequired", typing.Optional)  # noqa: B010
if not hasattr(datetime, "UTC"):
    setattr(datetime, "UTC", datetime.timezone.utc)  # noqa: B010
