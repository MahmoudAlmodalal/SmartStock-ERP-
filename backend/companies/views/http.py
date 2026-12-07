import json
from functools import wraps
from uuid import UUID

from django.http import JsonResponse
from django.views.decorators.cache import never_cache

from accounts.views import error

from ..errors import CompanyError


def endpoint(*methods, created=False):
    def decorate(view):
        @never_cache
        @wraps(view)
        def dispatch(request, **kwargs):
            if not request.user.is_authenticated or not request.user.is_active:
                return error("authentication_required", 403)
            if request.method not in methods:
                response = error("method_not_allowed", 405)
                response["Allow"] = ", ".join(methods)
                return response
            try:
                if "company_id" in kwargs:
                    try:
                        kwargs["company_id"] = UUID(kwargs["company_id"])
                    except ValueError:
                        return error("permission_denied", 403)
                return JsonResponse(
                    view(request, **kwargs),
                    status=201 if created and request.method == "POST" else 200,
                )
            except CompanyError as exc:
                return error(exc.code, exc.status)

        return dispatch

    return decorate


def payload(request, *fields):
    try:
        data = json.loads(request.body.decode()) if request.body else {}
    except ValueError, RecursionError:
        data = None
    if (
        (fields or request.body)
        and request.content_type != "application/json"
        or not isinstance(data, dict)
        or set(data) != set(fields)
    ):
        raise CompanyError("validation_error", 400)
    return data
