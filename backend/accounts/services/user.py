from django.core.validators import validate_email
from django.db import router, transaction
from django.views.decorators.debug import sensitive_variables


@sensitive_variables("password")
def create_user(model, email, password, fields, *, using):
    validate_email(email)
    user = model(email=email, **fields)
    user.set_password(password)
    using = using or router.db_for_write(model, instance=user)
    with transaction.atomic(using=using):
        user.save(using=using)
    return user
