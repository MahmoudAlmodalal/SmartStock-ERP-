def profile(m):
    return {"id": str(m.company_id), "name": m.company.name, "role": m.role}
