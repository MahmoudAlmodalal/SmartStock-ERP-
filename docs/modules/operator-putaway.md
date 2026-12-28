# Operator put-away from a Purchase Receipt

This opt-in route moves accepted units from a dedicated incoming hold into a saleable shelf of the same assigned warehouse. It consumes a submitted ERPNext Purchase Receipt and creates one Material Transfer and one append-only SmartStock Putaway record in the same transaction. Existing direct-to-shelf receipts keep their original flow.

## Setup on an isolated site

1. Install the updated app and migrate the site to create SmartStock Putaway. Leave the feature disabled until routing and balances have been checked.
2. Give the receiving employee the `receive_stock` capability and a current warehouse assignment. Use an active, non-group ERPNext hold under the warehouse group. Its warehouse name must equal the parent's warehouse name followed by ` Incoming Hold`. Never map that hold as a SmartStock location or physical warehouse. Dedicate it to accepted Purchase Receipts and this transfer path. A withdrawal without a matching operator record blocks further put-away for the affected item until investigated.
3. Add a private site configuration entry mapping the SmartStock company UUID and warehouse UUID to the full ERPNext warehouse ID, including the company abbreviation. Reload the site processes. A configured rehearsal alone cannot enable operator transfers.

```json
{
  "smartstock_putaway_holds": {
    "a0000000-0000-4000-8000-000000000001": {
      "a0000000-0000-4000-8001-000000000001": "North Incoming Hold - EX"
    }
  }
}
```

## Employee flow

Open the warehouse, choose **Put away stock** under the destination shelf and look up a submitted purchase receipt number. Select the exact receipt line, check the remaining units, then enter the quantity, scanned serials and supplier lot when applicable. Repeat on a second shelf to split the delivery. A pending transfer is bound to the current tab, user, company, warehouse and shelf. Check its status after a lost response before retrying. If the tab was closed, ask the supervisor to reconcile the original operation and ledger before attempting another transfer.

The command accepts whole quantities with a one-to-one stock unit conversion. Rows with rejected quantities, incomplete required quality inspections or ambiguous stock evidence require review. Tracked receipt lines must have one common lot at most, using the existing SmartStock batch namespace. Each scanned serial must belong to this receipt line and still be active in the incoming hold. The transfer checks both sides of the ledger and their bundle entries. Multi-lot rows and external warehouse adjustments need separate investigation. An open discrepancy or active count at the target shelf prevents new moves.

## Authenticated v1 methods

- GET `putaway_sources(company_id, warehouse_id, receipt)` lists accepted product and receipt child IDs. The server derives the supplier document, item and hold from native records.
- GET `preview_putaway(company_id, warehouse_id, receipt, receipt_detail, product_id, location_id)` reports receipt remainder and held bin quantity. The preview does not reserve stock.
- POST `confirm_putaway` takes the same fields, positive integer `quantity`, UUID `operation_ref`, and optional `serial_numbers` array and `batch_number`. Identical retries return the original stock entry. Changed receipt, target, units or scanned identities conflict.
- GET `putaway_result(company_id, warehouse_id, operation_ref)` verifies the posted movement and returns its original identifiers. A missing record returns HTTP 404. A new submission after an uncertain result must retain its original reference.

Production qualification still requires employee acceptance, physical scanners, a competing-writes rehearsal on this endpoint, and performance measurement on representative receipt history. Use `smartstock.test_putaway_operator` on a disposable fixture to verify split transfers, replay, current serial location, ledger quantities and denied access.
