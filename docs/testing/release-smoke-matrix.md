# Release smoke matrix (synthetic, 9 December 2026)

Scope: the flows a warehouse pilot would exercise first. Everything below runs on the CI fixture site with synthetic data only: no real seller files, no real customers, no real accounting destination, no real notification channel, no payment, no deploy. The column "Proof" names the run whose tests exercise the flow on ERPNext 16.62.0. The matrix is honest about what is NOT covered.

## Stock count

| Step | Proof | Synthetic result | Not covered |
|---|---|---|---|
| Count matches the system | 48165359216 | Nothing is posted, the count is recorded | Recounts of the same shelf |
| Surplus and shortage | 48165359216 | The difference posts as one correction and the balance equals the count | Valuation review of corrections |
| Empty shelf, reserved stock | 48165359216 | Counting an empty shelf works; a count below the reserved quantity is refused | Batch and serial counts |
| Roles | 48165359216 | Only manage_stock_counts (admins today) can count | A dedicated counter role |
| Report shows the correction | 48169108273 | The CSV totals match the ERPNext bin after a correction | Aging, valuation totals |

## Supplier receipt (BUY-001)

| Step | Proof | Synthetic result | Not covered |
|---|---|---|---|
| Supplier and draft order | 48185702374, 48188894258 | Supplier with audit; draft with validation and audit | Multi-line orders |
| Receive onto a shelf | 48194843660 | One Material Receipt adds the stock once; a repeat returns the same entry | Partial receipts, over-receipt |
| Rate check | 48194843660 | A product without an approved rate fails with receipt_rate_missing | Price differences vs the supplier invoice |
| Roles | 48194843660 | Viewer denied; admin allowed | A receiving-employee flow for supplier receipts |

## Invoice matching

| Step | Proof | Synthetic result | Not covered |
|---|---|---|---|
| Sales invoice from a delivery | 48108901350 (phase 11) | 2 pcs at EUR 10 give 20, linked, no stock effect, repeat returns the same invoice | Taxes, Finance-reviewed accounts |
| Sales return and credit note | 48112646551 (phase 11) | Credit note -20 and a delivery return linked to the originals | Partial returns, device returns |
| Supplier invoice match | 48199672588 | Amount must equal quantity x approved rate; recorded once; idempotency_conflict on different values | Real Purchase Invoice, payment, currency |
| Accounting transfer | 48126108572 (phase 12) | Pending transfer per invoice, claim once, retry without duplicates | A real destination; credit note transfers |

## Rollback and reversal

| Step | Proof | Synthetic result | Not covered |
|---|---|---|---|
| Cancel before pick | 48063860579 (phase 10) | A waiting build can claim the freed part | - |
| Cancel after pick, confirmed return | 48023800421 (phase 09) | Stock stays unavailable until the return is confirmed, then the shelf is whole again | Partial pick returns |
| Sales return | 48112646551 (phase 11) | Credit note plus delivery return, one stock ledger entry | Returning goods to a chosen shelf |
| Count correction reversal | 48165359216 | A second count corrects the first | An explicit reversal document |
| Review resolve | 48185643296 | A row closes once with an audit entry; fixed re-import closes its rows automatically | Bulk resolve |
| Supplier order rollback | 48281177718 | A draft is cancelled; a received order without an invoice is returned by one Material Issue; repeats post nothing; invoiced order and reserved goods are refused. Buttons: mock only (run 48292876522) | Reversing an invoiced order, partial receipts |

## What this matrix deliberately does not claim

- No real data: every run uses fixture companies, fixture products and synthetic files.
- No live integration: the accounting destination and the notification channel are synthetic callables.
- No payment and no deploy: nothing was bought, booked, published or merged to main.
- UI proof is mock-only: every screen ran against the mock server (88/88 e2e checks), not against a real ERPNext backend.
