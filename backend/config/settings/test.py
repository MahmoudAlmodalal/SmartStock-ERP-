from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F403
from .base import DATABASES

DEBUG = False
# Tests may only target the private Compose development service and a separate test DB.
if (
    DATABASES["default"]["HOST"] != "db"
    or DATABASES["default"]["NAME"] != "smartstock_dev"
):
    raise ImproperlyConfigured("Tests require the local db service and smartstock_dev")
DATABASES["default"]["TEST"] = {"NAME": "test_smartstock_foundation"}
