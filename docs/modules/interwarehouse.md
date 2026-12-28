# Replenishment transfers between warehouses · SS-05

This workflow moves whole units of ordinary stock between two assigned warehouses of one company. It does not move stock already allocated to a sales order. Serial and lot-controlled items are refused. Direct ERPNext access to the dedicated warehouses must be restricted to trusted operators.

## Configure a synthetic rehearsal

Migrate the site to install SmartStock Transfer and SmartStock Transfer Event. Create dedicated leaf warehouses in the same ERPNext company with the exact warehouse names below. Keep these warehouses outside SmartStock Location mappings, sales, picking, manufacturing and incoming holds. Start with empty buffers. Set the following in the private site configuration, replacing example values with real fixture identifiers.

```json
{
  "smartstock_interwarehouse": {
    "<company uuid>": {
      "enabled": true,
      "operators": ["worker@example.test", "supervisor@example.test"],
      "source": "<source SmartStock warehouse uuid>",
      "destination": "<destination SmartStock warehouse uuid>",
      "reserved": "Transfer Outbound - CO",
      "transit": "Transfer Transit - CO",
      "received": "Transfer Inbound - CO"
    }
  },
  "smartstock_transfer_approvers": {
    "<company uuid>": ["supervisor@example.test"]
  }
}
```

The three stock warehouse values are full ERPNext document IDs including the company abbreviation. Every operator needs active company membership, dispatch or order management authority, and assignments for both warehouses. An independent approver additionally needs approval authority and an entry in the company approver list. Keep the route unchanged until the last transfer has closed.

## Operate

1. Under Warehouse, select the source and destination shelves, enter the exact SKU and a positive whole quantity, then request a transfer. The request alone moves no stock.
2. A different authorized person approves and physically segregates the goods on the outbound shelf. The material transfer debits free source stock and credits the outbound buffer. Confirm preparation there.
3. Confirm dispatch at handoff. The transit warehouse contains goods in transit. At destination, confirm only the good units actually received. Partial receipts remain in the inbound buffer until the transfer is complete.
4. Confirm the final move to the destination shelf to make the units available. Before departure the requester or an eligible approver can cancel and physically restore the stock. After departure, an eligible independent approver can confirm a full physical return to source before any receipt.
5. Use Recover last action after a lost acknowledgement. The same actor and company retry the identical command with its original operation reference. The server reads the recorded result before taking a second action. A changed payload or stale revision fails with HTTP 409.

## API and verification

During transit, including after a partial receipt, `damage` or `loss` with a reason places the transfer on hold. An independent configured approver who neither requested the transfer nor reported the incident may use `clear` with a reason after locating and inspecting the remaining units. These commands record events without posting stock. If units remain missing or damaged, leave the hold open for investigation. This workflow does not post write-offs.

`list_transfer_options` and `list_transfers` return assigned shelves and active transfers. POST `request_transfer` with company_id, operation_ref, source_location, destination_location, sku and quantity. POST `advance_transfer` with company_id, transfer_id, operation_ref, revision and action. Valid actions are reserve, prepare, dispatch, receive (quantity), close, cancel (reason) and return (reason). GET `transfer_result` with company_id and operation_ref returns the recorded actor-specific result or an unconfirmed status.

Run `bench --site <disposable-fixture-a> run-tests --module smartstock.test_transfer_operations` on an isolated seeded site. The test checks same-code shelves in different warehouses, independent approval, partial receipt, revoked access, operation history and the ten native ledger entries behind five movements.
