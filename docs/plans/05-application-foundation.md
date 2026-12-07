# 05 · Application foundation

**Backlog APP-001.** Requires [phase 04](04-receiving-screen.md). Expand the receiving prototype into the shared SmartStock application shell.

## Work

1. Add the brand assets, navigation, signed-in user menu and company switcher. Use the selected company in the route and refresh authorized data on switch. Support light and dark themes.
2. Complete sign-in, sign-out, password reset and expired-session behavior using the site session. Carry the same authorized context into the product, warehouse and receiving screens.
3. Apply reusable form, table, status and error patterns across German, English and Arabic. Keep SKU, document and location codes legible in Arabic. [Frontend design system](../product/design-system.md)

## Acceptance

- The app starts from the tenant login page. Refresh and sign-out produce the expected navigation and access state. An expired session prevents submission until the user signs in.
- Verify company switching across two independent tabs, desktop and tablet layouts, light and dark themes, keyboard navigation, and Arabic RTL. Repeat the receiving smoke test through the shared shell.
- Publish the shell as the base for [phase 06](06-organizations-and-memberships.md).
