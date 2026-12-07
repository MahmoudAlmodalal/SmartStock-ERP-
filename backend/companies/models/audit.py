from django.conf import settings
from django.db import models

from .company import Company


class AuditEvent(models.Model):
    company = models.ForeignKey(Company, on_delete=models.PROTECT)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT
    )
    operator = models.CharField(max_length=200, blank=True)
    source = models.CharField(max_length=32)
    action = models.CharField(max_length=40)
    target = models.CharField(max_length=64)
    before = models.JSONField()
    after = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
