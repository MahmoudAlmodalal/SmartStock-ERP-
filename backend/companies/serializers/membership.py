from ..models.membership import state


def membership_data(member):
    return {"id": member.pk, "email": member.user.email, **state(member)}
