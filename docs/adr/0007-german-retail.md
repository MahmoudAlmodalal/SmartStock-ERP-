# ADR-0007 — Launch the expanded retail offer in Germany first

Accepted 17 December 2026 by the product owner during release planning.

The first paid offer targets German electronics retailers with multiple warehouses, purchasing, repairs and an online checkout. This supersedes the narrower Starter sequencing in the original pilot. The [current requirements](../product/requirements.md) define the retained regression cases.

Keep the separate Frappe sites from ADR-0002 and the ERPNext document authority from ADR-0003. Use the DATEV option in ADR-0004 for German launch acceptance. Preserve generic and previously configured integrations. Retain both delivery modes in ADR-0005. Hosted onboarding and renewals are operator-managed, with separate subscription and retail finances.

Target a cloud TSE and independently operated card terminals. Require explicit approval before paid activation. An offline draft must not become a finalized sale without a confirmed online transaction. Release evidence must distinguish payment capture, fiscal signing, inventory movement, invoice issuance and external accounting acceptance.
