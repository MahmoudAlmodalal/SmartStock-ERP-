# Register rehearsal for billed orders (#49)

Use a disposable ERPNext site with synthetic orders only. Migrate the app so
`SmartStock POS Event` and `SmartStock POS Review` are installed. Configure existing
`smartstock_receivables` cash and standalone terminal accounts for the
company and currency. No external transactions are initiated.

The site setting `smartstock_pos_registers` defaults to off. Example with
synthetic identifiers for one branch and warehouse follows.

```json
{
  "smartstock_pos_registers": {
    "a0000000-0000-4000-8000-000000000001": {
      "R-01": {
        "branch": "Berlin",
        "warehouse_id": "a0000000-0000-4000-8001-000000000001",
        "currency": "EUR",
        "operators": ["administrator@smartstock.example.com"]
      }
    }
  }
}
```

Use uppercase register IDs (letters, digits, underscores and hyphens).
Explicit operators need either invoice management or the Cashier role with
an active warehouse assignment. Each request rechecks company membership,
register, actor and warehouse. Close the shift before changing register
configuration or cashier. A replacement cashier opens a new shift.

## Operator flow

1. Open the register with counted cash. Enter paid-in and paid-out movements
   with reasons. These are drawer movements only. Finance must reconcile the
   corresponding transfers separately.
2. Look up an exact order number, external reference or UUID. Every picked
   source must belong to the register warehouse. The order must already be
   dispatched and invoiced in register currency. This workflow collects the
   exact remaining amount and never ships stock or creates another invoice.
3. Use cash, an independently confirmed standalone terminal reference or
   both. Never enter card details. If a terminal response is uncertain,
   investigate the device before recording or initiating another payment.
4. Verify submitted Payment Entries against ERPNext and physical tender
   totals. Printing or reopening a historical result must not charge again.
5. Count cash and enter the gross card total from the independent terminal
   when card sales exist. Send this decimal string as `counted_card` on
   close. A discrepancy records a review flag and the signed cash and card
   differences. Closing checks each Payment Entry against the original
   journal, company, currency and amount. A missing or cancelled entry blocks
   closing. Retain the close result for independent review. Expected
   cash includes opening float, cash collected and net drawer movements.
   Exclude returns or external reversals from this rehearsal.

## API and recovery

Under `smartstock.api.v1`, authenticated GETs are `pos_registers`,
`pos_shift`, `pos_basket` and `pos_result`. POSTs are `open_pos_shift`,
`record_pos_movement`, `complete_checkout` and `close_pos_shift`. Use a unique
UUID `operation_ref` per command, decimal strings for money, and the opening
reference as `shift_id` after open. The register serializes commands under
the company lock. A matching retry restores the original snapshot, even
after close. A conflicting reference fails with HTTP 409.

On response loss, check `pos_result` with company, register and the original
operation reference. A 404 does not prove the original write failed.
Retry only the identical request and never repeat the terminal transaction.
Refresh `pos_shift` for current totals. Check payment entries when
reconciling external reversals or uncertain outcomes.

## Independent variance review

Add the reviewer to the register's operators and to the company list under
`smartstock_pos_supervisors`. Both invoice management and approval rights
are required. A cashier cannot resolve their own closing difference.
Use **Review shift differences** in the register to load up to 50 outstanding
closes, oldest first. Enter the decision and a supporting reference. Do not
include customer or card details. Only the reference, reviewer and explanation
are recorded. The original counted amounts, shift totals and ERPNext payment
entries remain unchanged. Any accounting adjustment is a separate Finance
operation.

GET `pos_variances` uses the register scope. POST `resolve_pos_variance` with
`company_id`, `register_id`, `close_ref`, a new UUID `operation_ref` and
`resolution`. An uncertain response retains the exact same request in the
current tab until confirmed. A second decision for the same closing event
conflicts, including from another tab.

The journal cannot serve as fiscal evidence. Walk-in baskets, cancellations,
refunds, autonomous terminal resolution and
fiscal receipt issuance are outside this collection workflow. Keep commercial
checkout disabled pending those controls and independent acceptance.
