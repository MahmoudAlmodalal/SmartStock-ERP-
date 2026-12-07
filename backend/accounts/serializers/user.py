def identity(user):
    return {"id": user.pk, "email": user.email}
