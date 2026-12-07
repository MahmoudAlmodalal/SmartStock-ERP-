from django.conf import settings
from django.db import models

from .company import Company


class Role(models.TextChoices):
    OWNER = "owner"
    ADMIN = "admin"
    WAREHOUSE = "warehouse_employee"
    VIEWER = "viewer"


class CompanyMembership(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    role = models.CharField(max_length=24, choices=Role)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["company", "user"], name="membership_unique"
            ),
            models.CheckConstraint(
                condition=models.Q(role__in=Role.values), name="membership_valid_role"
            ),
        ]


def state(member):
    return {"role": member.role, "is_active": member.is_active}
