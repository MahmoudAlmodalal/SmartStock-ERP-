# 12 · Accounting connector

**Backlog FIN-001B.** Requires [phase 11](11-invoice-issuance.md). Live qualification also requires the pilot accountant to confirm the accounting program, supported intake method and account and tax mappings.

## Work

1. Test delivery behavior using a synthetic destination. When the accounting program is selected, build its supported import or API path. Map the approved invoice fields and store destination credentials outside the repository.
2. Dispatch after commit and periodically enqueue pending transfers for each site. Both paths use the same company, invoice and destination key. Before sending, a worker atomically claims a pending row and commits its in-flight state. Concurrent jobs skip claimed and confirmed transfers.
3. On acknowledgement, record the external reference and mark the transfer confirmed. Treat a lost acknowledgement or abandoned in-flight claim as ambiguous. Retry with the same key where the destination enforces idempotency. Otherwise mark it as needing reconciliation and require Finance to resolve the earlier attempt before resending. Provide an authorized retry from the existing transfer record. [Accounting delivery decision](../decisions/architecture-decisions.md#adr-0004--start-with-seller-order-files-and-a-single-accounting-destination)

## Acceptance

- Stop the issuer after the invoice transaction commits and before enqueue. Restart with an empty queue. The periodic scan must deliver the pending invoice without a manual retry. Race the scan with the after-commit job and verify one external posting.
- A network interruption, worker retry or repeated click produces one reconciled financial posting in the selected accounting program.
- Finance matches company, invoice reference, totals, taxes and correction records across ERPNext and the accounting destination.
- Record destination setup and reconciliation steps in the handoff. Synthetic checks can finish before the accounting program is known. Live reconciliation is required for the commercial [pilot](14-release-and-warehouse-pilot.md).

## Evidence: connector slice 1

- smartstock/accounting.py: atomic claim (locking read, then commit of in_flight), delivery, 5 minute scan, settlement of abandoned claims, authorized retry. Issue also enqueues delivery after commit (API layer only, not covered by tests).
- Synthetic destination only. CI run 48126108572: 100 tests, OK, on ERPNext. No real accounting program is connected, and its mapping, accounts and taxes are unconfirmed.
- Not tested: two real concurrent workers, a real stop between commit and enqueue (the scan test covers the pending row without any enqueue).

## Evidence: orders screen sync status and retry

- The invoice panel shows the sync status and accounting reference, a send-again button for pending transfers, and for unclear ones a question (posted or not posted, with the earlier reference) before sending. Checked on the mock server only (77 e2e checks). CI run 48128485531: 100 tests, OK. Not verified against a live ERPNext UI.

## Handoff: destination setup and reconciliation

Setup (when the accounting program is chosen):
1. Write a callable `post(transfer_key, payload) -> external_reference`. Raise `DeliveryRejected` when sure nothing was posted and `DeliveryUnknown` when unsure. Set `post.idempotent = True` only if the program enforces the transfer key.
2. Name it in the site config as `smartstock_accounting_destination`. Keep credentials in the site config or environment, never in the repository.
3. Confirm with the accountant: program, intake method, account and tax mappings. None are confirmed yet.

Reconciliation:
- Finance compares company, invoice number, totals, taxes and credit notes in ERPNext against the program. A transfer in `needs_reconciliation` is settled in the orders screen: state whether the earlier attempt was posted (with its reference) or not posted, then send again.
- Credit notes are not queued as their own transfer yet.
- Live reconciliation is required before the commercial pilot (phase 14).
