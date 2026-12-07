# Frontend design system

SmartStock uses Vue, TypeScript, Vite and Frappe UI. Keep the browser application on the tenant's HTTPS origin under `/smartstock`. Keep the worker's screens centered on finding stock, taking action and confirming the result. Company context stays visible in the header and in every editable route.

## Foundations

| Element | Specification |
|---|---|
| Brand | Use the SmartStock ERP wordmark and favicon throughout sign-in and the app shell. Approve the production logo during the frontend foundation. |
| Type and spacing | Use the system sans-serif family with a fallback covering Arabic. Use tabular numerals in quantity columns. Use an 8-pixel base spacing scale and 44-pixel primary touch targets. |
| Color and theme | Extend Frappe UI semantic tokens for surface, text, borders, action, status and focus. Supply light and dark values, keep status text and icons beside color, and test contrast against WCAG 2.2 AA. |
| Layout | Use collapsible navigation, a company switcher, breadcrumbs and a dedicated content area. Use CSS logical properties and mirror navigation and directional icons in Arabic. |
| Locale | Set German by default and offer English and Arabic. Set both `lang` and `dir`. Use `Intl` for display and submit canonical quantities and timestamps. Keep SKUs, order references and location codes in their original direction inside Arabic text. |
| Forms | Use persistent labels, accessible error associations, keyboard focus management and field-level feedback. Provide loading, empty, no matches, retry, conflict and access-denied states. Keep pending receipt input attached to its site, company and user. |

## Screens

| Screen | Main interaction |
|---|---|
| Sign-in, onboarding and settings | Sign in, reset password, accept an invitation, choose language and theme, and see account and membership status. |
| Dashboard | Start with available stock and orders waiting for pick, assembly or dispatch. Link each count to its scoped list. Add finance and purchasing KPIs when those sources are available. |
| Products, warehouses and inventory | Search and page on the server. Show location codes, unit and stock states on a single view. Keep warehouse context when location codes repeat. |
| Receiving | Select product, warehouse and location, show the unit, accept quantity, review and submit. Show the receipt reference and updated quantities. Resolve an uncertain response using the original operation reference. |
| Orders and logistics | Show import exceptions, reservations, pick quantities, locations, assembly status and dispatch status. On tablet, show the active pick line and next action with the order number in view. Print the internal pick list and external delivery note as separate templates. |
| Sales, purchasing, finance and reports | Reuse searchable lists, document status, details, actions and exports. Show the shipment and accounting transfer independently. Hide actions outside the user's capabilities and enforce them on the server. |
| Administration | Show active organization and company, memberships, role changes, invitations and audit history. Confirm actions that revoke access or affect a posted document. |

Acceptance covers desktop and tablet, German, English and Arabic, both text directions, keyboard-only operation, and both themes. Add screenshot and accessibility assertions to the browser suite. [WCAG 2.2](https://www.w3.org/TR/WCAG22/) · [Frappe UI](https://ui.frappe.io/)
