import json

from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.debug import sensitive_variables

from ..serializers.user import identity
from ..services.session import end_session, start_session
from ..validators.credentials import login_credentials
from .http import endpoint, error


@endpoint("GET")
def csrf(request):
    return JsonResponse({"csrfToken": get_token(request)})


@endpoint("POST")
@sensitive_variables()
def login(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except ValueError, RecursionError:
        data = None
    if request.content_type != "application/json" or not isinstance(data, dict):
        return error("validation_error", 400)
    email, password, fields = login_credentials(data)
    if fields:
        return error("validation_error", 400, fields=fields)
    user = start_session(request, email, password)
    if user is None:
        return error("invalid_credentials", 403)
    return JsonResponse({"user": identity(user), "csrfToken": get_token(request)})


@endpoint("GET")
def me(request):
    if not request.user.is_authenticated or not request.user.is_active:
        return error("authentication_required", 403)
    return JsonResponse({"user": identity(request.user)})


@endpoint("POST")
def logout(request):
    end_session(request)
    return HttpResponse(status=204)
