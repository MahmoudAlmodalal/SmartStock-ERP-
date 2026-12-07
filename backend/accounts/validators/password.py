from django.core.exceptions import ValidationError


def validate_password_input(password):
    if not isinstance(password, str) or not 1 <= len(password) <= 4096:
        raise ValidationError("Password must contain between 1 and 4096 characters.")
    try:
        password.encode("utf-8")
    except UnicodeError as exc:
        raise ValidationError("Password must be valid Unicode.") from exc
