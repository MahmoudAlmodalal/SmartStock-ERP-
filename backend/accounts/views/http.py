from functools import wraps

from django.http import JsonResponse
from django.views.decorators.cache import never_cache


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
