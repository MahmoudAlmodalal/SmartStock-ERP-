# Palestine pilot

Use a dedicated empty site with ERPNext and SmartStock installed, before creating a company.
The command initializes ERPNext, enables stock reservations, serial tracking and multicurrency billing,
and submits stock, sales and accounting documents. Keep the site disconnected from external accounting.

From the bench directory, replace `demo.localhost` with your demo site. To set the manager's password
on the first run, use a private shell prompt. The command sends no invitations.

```bash
read -rsp 'Demo manager password: ' SMARTSTOCK_DEMO_PASSWORD
export SMARTSTOCK_DEMO_PASSWORD
bench --site demo.localhost execute smartstock.demo.seed_palestine_pilot
unset SMARTSTOCK_DEMO_PASSWORD
bench --site demo.localhost execute smartstock.verify_demo.verify_palestine_pilot
```

The check replays the command, compares record counts and reads the initial dashboard, reporting,
warehouse, sales, assembly, accounting and repair data. Run it before moving orders during a demo.
The first successful seed fixes the snapshot date. Later runs return `created: false` and preserve
passwords, documents and demo changes. Use another empty site for a fresh timeline.

Sign in at `/smartstock/` as **manager@ufq.example** and choose **العربية** in the language menu.
The browser remembers the language. If you skipped the prompt, set the manager password in Frappe.

| Demo job | Login | SmartStock permissions |
| --- | --- | --- |
| Owner | owner@ufq.example | Owner |
| Warehouse manager | manager@ufq.example | Administrator with receiving |
| Receiver | receiver@ufq.example | Warehouse Employee with receiving |
| Picker and technician | technician@ufq.example | Warehouse Employee with PC assembly |
| Accountant | accountant@ufq.example | Administrator with Finance as the default view |

The manager can demonstrate all operational screens, including sales picking. SmartStock currently
requires Administrator for sales picking and invoicing. The technician can pick serialized build parts.

## Walkthrough

1. Open Warehouse to see four saleable shelves, staged goods and one unavailable SSD.
   The ERPNext warehouse group **Q-01 · منطقة العزل والفحص** contains the dedicated returns quarantine.
   SmartStock excludes it from picking and shows its quantity under **في عزل المرتجعات**.
2. In Orders, open **عمر أبو عودة** and view the invoice for **فشل الإرسال للمحاسبة**.
   The missing account mapping is intentional. **نور شاهين** has the confirmed ILS invoice.
   Both connector outcomes are simulated locally. Keep the connector disabled to preserve the failed transfer.
3. Open **تجميعة ألعاب RTX 4070** for **باسل الدحدوح** to see six reserved serials.
   Maintenance has a newly received desktop and a laptop under repair.
4. Finance shows an accepted historical CSV batch. Reports compares month-to-date sales and
   purchases with the preceding equal-length period. Earlier invoices also cover a rolling 30-day comparison.

All names, costs, prices, the inclusive 16% example tax and the exchange rate of 0.28 USD per ILS
are illustrative. The supplier posting profile applies only while seeding.
