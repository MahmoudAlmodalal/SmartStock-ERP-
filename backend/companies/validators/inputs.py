from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from accounts.models import User

from ..errors import CompanyError


def clean_text(value, limit):
    if isinstance(value, str):
        value = value.strip()
        if value and len(value) <= limit and "\0" not in value:
            try:
                value.encode()
                return value
            except UnicodeError:
                pass
    raise CompanyError("validation_error", 400)


def clean_email(email):
    email = User.objects.normalize_email(clean_text(email, 254))
    try:
        validate_email(email)
    except ValidationError:
        raise CompanyError("validation_error", 400) from None
    return email
