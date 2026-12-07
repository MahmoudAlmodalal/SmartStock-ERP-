from uuid import uuid4

from accounts.models import User
from companies.services import bootstrap


def user(name, **options):
    return User.objects.create_user(name + "@example.com", **options)


def new_company(owner, name):
    return bootstrap(uuid4(), name, owner.email, "test operator")
