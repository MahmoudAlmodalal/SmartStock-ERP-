from accounts.models import User


def lock_active_user_by_email(email):
    return (
        User.objects.select_for_update(no_key=True)
        .filter(email=email, is_active=True)
        .first()
    )


def lock_active_user_by_id(user_id):
    return (
        User.objects.select_for_update(no_key=True)
        .filter(pk=user_id, is_active=True)
        .exists()
    )
