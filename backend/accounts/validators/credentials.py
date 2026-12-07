from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.views.decorators.debug import sensitive_variables

from ..models import User
from .password import validate_password_input


@sensitive_variables()
def login_credentials(data):
    raw_email = data.get("email")
    password = data.get("password")
    email = (
        User.objects.normalize_email(raw_email) if isinstance(raw_email, str) else ""
    )
    fields = {}
    try:
        validate_email(email)
        email.encode("utf-8")
        if len(email) > User._meta.get_field("email").max_length or "\x00" in email:
            fields["email"] = "invalid"
    except ValidationError, UnicodeError:
        fields["email"] = "invalid"
    try:
        validate_password_input(password)
    except ValidationError:
        fields["password"] = "invalid"
    return email, password, fields
