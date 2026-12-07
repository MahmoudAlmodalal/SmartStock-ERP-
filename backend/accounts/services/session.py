from django.contrib import auth
from django.db import transaction
from django.views.decorators.debug import sensitive_variables


@sensitive_variables("password")
def start_session(request, email, password):
    with transaction.atomic():
        user = auth.authenticate(request, email=email, password=password)
        if user is not None:
            auth.login(request, user)
    return user


@transaction.atomic
def end_session(request):
    auth.logout(request)
