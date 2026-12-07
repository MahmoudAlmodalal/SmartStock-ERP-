from ..models import AuditEvent


def record(company, action, target, before, after, actor=None, operator=""):
    AuditEvent.objects.create(
        company=company,
        action=action,
        target=str(target),
        before=before,
        after=after,
        actor=actor,
        operator=operator,
        source="bootstrap_company" if operator else "application",
    )
