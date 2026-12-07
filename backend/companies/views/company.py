from ..permissions.membership import CAPABILITIES, authorize
from ..selectors.membership import company_list
from ..serializers.company import profile
from ..services.company import rename
from .http import endpoint, payload


@endpoint("GET")
def companies(request):
    rows = company_list(request.user)
    return {"companies": [profile(m) for m in rows]}


@endpoint("GET", "PATCH")
def company(request, company_id):
    if request.method == "PATCH":
        rename(request.user, company_id, **payload(request, "name"))
        return {"ok": True}
    m = authorize(request.user, company_id, "company.view")
    return {**profile(m), "capabilities": sorted(CAPABILITIES[m.role])}
