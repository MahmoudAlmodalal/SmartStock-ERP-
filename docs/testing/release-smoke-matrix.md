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
| Supplier and draft order | 48185702374, 48188894258 | Supplier with audit; draft with validation and audit | - |
| Multi-line order | 48304021927 | Up to 20 distinct lines; receipt, invoice and return work on all lines at once; one missing rate blocks the whole receipt | Per-line prices other than the approved rate |
| Receive onto a shelf | 48194843660 | One Material Receipt adds the stock once; a repeat returns the same entry | - |
| Partial receipts | 48312410031 | Per-line quantities with a reference; status partial until complete; remaining quantities; a repeated reference posts nothing; over-receipt refused (receipt_exceeds_order) | Receiving into several shelves in one call |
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
| Supplier order rollback | 48281177718 | A draft is cancelled; a received order without an invoice is returned by one Material Issue; repeats post nothing; reserved goods are refused | - |
| Reverse an invoiced or partial order | 48317737132 | Needs manage_invoices; returns the goods and voids the invoice (record kept, invoice_voided, audit entry); a partial order is returned in full across all its receipts | A real Purchase Invoice credit note (none exists yet) |

## Real-browser smoke (real ERPNext backend, CI run 48361905716, 38/38 checks)

A real browser drives the real screens against the disposable fixture site behind the HTTPS gateway. Synthetic data only. Screenshots are in the CI artifact real-backend-screenshots.

| Flow | Real checks |
|---|---|
| Sign-in, receiving, balances, history, warehouse | Boot, login form, product list, shelf search, receipt with a non-mock reference, balances, history after reload, warehouse totals and shelves |
| Supplier path | Add supplier, order, receive, return; second product; two-line order; part receipt (2/5); receive the rest; invoice (5 x 10 + 3 x 5 = 65); return and void; suppliers and orders listed again after a reload |
| Sales path | Import, confirm and reserve, pick list printout (Kommissionierliste), pick, dispatch, delivery note printout (Lieferschein), issue invoice, invoice printout (Rechnung), return with quarantine and approval, credit note |
| Members | List, invite and revoke (no email is sent), company profile saved and kept after a reload (one flaky failure seen once on main run 48356049106; hypothesis and fix in Members.vue, not proven) |
| Stock count | Empty count refused in the form; count posted and listed |

Real bugs this found: the Catalog screen did not load suppliers and orders when opened; main was red on a race in the product list check; the CI workflow had a duplicated key that stopped all runs on main for a while.

Not yet run in a real browser: the build (assembly) screens and its parts-list printout (the API level is covered by the HTTPS check), role changes and owner transfer, the accounting-transfer retry and reconcile screens, notifications, settings, reports and finance screens, the PDF printouts (no screen button).

## What this matrix deliberately does not claim

- No real data: every run uses fixture companies, fixture products and synthetic files.
- No live integration: the accounting destination and the notification channel are synthetic callables.
- No payment and no deploy: nothing was bought, booked, published or deployed.
- Screens not listed in the real-browser section are proven against the mock server only (mock e2e), not against a real ERPNext backend.
