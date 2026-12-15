# Pilot accounting acceptance

Keep a completed copy in the approved private evidence location. On [the Finance ticket](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/27) share only the dated decision, candidate revision, reviewer roles, anonymized counts and a safe evidence reference. Never include credentials, customer details or raw exports.

## Before testing

Record the candidate, test company, actual program and version, intake method, authorized accountant and Finance lead, reconciliation cutoff and timezone. Keep migration rehearsals disconnected. Use a separate approved test destination with synthetic records.

| Finance approval | Approved value or reference | Reviewer and date |
|---|---|---|
| Currency, precision, rounding and price source | Pending | Pending |
| Sales, purchases, tax codes, freight, discounts and account mappings | Pending | Pending |
| Payment methods, allocations, credits and refunds | Pending | Pending |
| Supported document types and excluded fields with alternate checks | Pending | Pending |
| Destination duplicate protection, lookup method and retry owner | Pending | Pending |

## Test cases

For each case record source and destination references, expected and actual amounts, difference, posting count, reviewer, date, pass or hold and retest reference. Compare company, party, currency, posting date, lines, tax, freight, discounts, original references, open amounts and allocations. Explain every difference at approved precision.

| Case | Expected result | Decision |
|---|---|---|
| [Stocked reference order](fixtures/README.md) | Five lines and nine units reconcile to the shipment and one invoice. Invoicing causes no additional stock movement. | Pending |
| [Assembled PC](fixtures/README.md) | One finished unit billed. Verify component costs once against ERPNext and match the destination invoice. | Pending |
| Split shipment | Reconcile the two invoices, partial payment, final allocation, inspected return, credit and refund below. | Pending |
| Rejected account mapping | Prove zero postings before correction. Retry with the original identity and verify one posting. | Pending |
| Timeout after posting | Suppress the response in the test environment. Look up the original reference before manual resend. Resolve a prior posting without re-entry and verify one destination record. | Pending |
| Duplicate replay | Replay a confirmed transfer and verify unchanged destination counts, balances and references. | Pending |
| Supplier cycle | Match approved receipt cost, landed cost, partial bills, payment, supplier return and credit to ERPNext and the agreed destination scope. | Pending |

### Split shipment control totals

Use the [approved example](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/20#issuecomment-7691650428) for rehearsal only. Replace the illustrative tax with the approved mapping for acceptance and recompute totals.

1. Ship two units at 100 each, then one. Add 10 freight per shipment. At 10% illustrative tax, invoices A and B total 231 and 121.
2. Apply 150 to A. Verify outstanding amounts of 81 and 121. Allocate the next 202 to clear both.
3. Return and inspect one unit from A. Retain freight. Credit 110 against A and verify 352 cash collected and 110 available credit. Refund 110 once. Verify net collections of 242, zero outstanding, zero unused credit and unchanged B.
4. Check net revenue of 220 and tax of 22. At 60 cost per unit and 8 plus 6 outbound and 2 return freight, verify gross profit of 100 and contribution after freight of 84. In a separate price-only credit case verify unchanged stock and cost.

Hold if any posting is missing, ambiguous or duplicated, if manual re-entry is required or if any difference is unexplained. Record separate dated decisions from the accountant and Finance lead.
