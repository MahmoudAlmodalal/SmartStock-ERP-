import json
from functools import wraps

from django.contrib import auth
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_variables

from .models import User, validate_password_input


def error(code, status, **details):
    return JsonResponse({"error": {"code": code, **details}}, status=status)


def endpoint(method):
    def decorate(view):
        @never_cache
        @wraps(view)
        def dispatch(request):
            if request.method != method:
                response = error("method_not_allowed", 405)
                response["Allow"] = method
                return response
            return view(request)

        return dispatch

    return decorate


@never_cache
def csrf_failure(request, reason=""):
    return error("csrf_failed", 403)


@endpoint("GET")
def csrf(request):
    return JsonResponse({"csrfToken": get_token(request)})


def identity(user):
    return {"id": user.pk, "email": user.email}


@endpoint("POST")
@sensitive_variables()
def login(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except ValueError, RecursionError:
        data = None
    if request.content_type != "application/json" or not isinstance(data, dict):
        return error("validation_error", 400)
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
    if fields:
        return error("validation_error", 400, fields=fields)
    user = auth.authenticate(request, email=email, password=password)
    if user is None:
        return error("invalid_credentials", 403)
    auth.login(request, user)
    return JsonResponse({"user": identity(user), "csrfToken": get_token(request)})


@endpoint("GET")
def me(request):
    if not request.user.is_authenticated or not request.user.is_active:
        return error("authentication_required", 403)
    return JsonResponse({"user": identity(request.user)})


@endpoint("POST")
def logout(request):
    auth.logout(request)
    return HttpResponse(status=204)
