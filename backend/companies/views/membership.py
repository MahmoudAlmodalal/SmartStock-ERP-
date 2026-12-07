from ..permissions.membership import member_list
from ..serializers.membership import membership_data
from ..services.membership import mutate
from .http import endpoint, payload


@endpoint("GET", "POST", created=True)
def memberships(request, company_id):
    if request.method == "POST":
        target = mutate(
            request.user, company_id, "add", **payload(request, "email", "role")
        )
        return {"id": target.pk}
    rows = member_list(request.user, company_id)
    return {"memberships": [membership_data(member) for member in rows]}


@endpoint("POST")
def membership_action(request, company_id, membership_id, action):
    fields = ["role"] if action == "change-role" else []
    target = mutate(
        request.user,
        company_id,
        action,
        membership_id=membership_id,
        **payload(request, *fields),
    )
    return {"id": target.pk}
