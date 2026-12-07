from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import models
from django.db.models.functions import Lower

# PostgreSQL btrim needs the explicit set of characters removed by Python str.strip().
EMAIL_WHITESPACE = (
    "\t\n\v\f\r\x1c\x1d\x1e\x1f \x85\xa0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)


def validate_password_input(password):
    if not isinstance(password, str) or not 1 <= len(password) <= 4096:
        raise ValidationError("Password must contain between 1 and 4096 characters.")
    try:
        password.encode("utf-8")
    except UnicodeError as exc:
        raise ValidationError("Password must be valid Unicode.") from exc


class UserManager(BaseUserManager):
    @classmethod
    def normalize_email(cls, email):
        return (email or "").strip().lower()

    def get_by_natural_key(self, username):
        return super().get_by_natural_key(self.normalize_email(username))

    async def aget_by_natural_key(self, username):
        return await super().aget_by_natural_key(self.normalize_email(username))

    def create_user(self, email, password=None, **fields):
        email = self.normalize_email(email)
        validate_email(email)
        user = self.model(email=email, **fields)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email, password=None, **fields):
        for flag in ("is_staff", "is_superuser"):
            if fields.setdefault(flag, True) is not True:
                raise ValueError(f"{flag} must be True")
        return self.create_user(email, password, **fields)


class User(AbstractUser):
    username = None
    email = models.EmailField(unique=True)
    session_version = models.PositiveBigIntegerField(default=0, editable=False)
    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = []
    objects = UserManager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(
                    email=Lower(
                        models.Func(
                            "email", models.Value(EMAIL_WHITESPACE), function="BTRIM"
                        )
                    )
                )
                & ~models.Q(email=""),
                name="accounts_email_canonical",
            ),
        ]

    def _get_session_auth_hash(self, secret=None):
        return f"{super()._get_session_auth_hash(secret)}:{self.session_version}"

    def set_password(self, raw_password):
        if raw_password is not None:
            validate_password_input(raw_password)
        super().set_password(raw_password)

    def save(self, *args, **kwargs):
        self.email = UserManager.normalize_email(self.email)
        validate_email(self.email)
        return super().save(*args, **kwargs)
