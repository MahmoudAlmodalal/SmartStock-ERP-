# Managed subscriptions for one tenant site

Platform operators record the agreed plan, externally issued renewal invoices and confirmed EUR receipts. The operator reconciles money in the approved external system first. These commands never debit an account, send messages, issue statutory invoices or post to the retailer's ERPNext ledger.

Each site has its own private, ordered history. No browser endpoint or ordinary user permission is granted. The site administrator and anyone controlling its database remain trusted. Protect site backups, files, shell access and captured output accordingly. Customer-installed operators can administer their own installation. This is an operational register, with no remote licensing enforcement.

## Enable an agreed contract

1. Install the app update, take a backup and migrate the selected site through the normal release procedure. Use a disposable site to rehearse first. Never apply these commands to all sites.
2. Confirm the site timezone, authorized operator identity, contract end date, number of active SmartStock warehouses across all companies and approved allowance. The examples use fictional references and terms.
3. Enable the setting only for the contracted site. Reload the site's application processes through the deployment runbook so web and Bench see the same configuration.

```sh
bench --site retail.example.test set-config -p smartstock_managed_subscription 1
bench --site retail.example.test execute smartstock.subscriptions.status
```

Without the setting, legacy sites skip the subscription check and the operator commands refuse billing changes. When enabled but unenrolled, the site reports `unconfigured` and declines new warehouses until the first event. Missing or stale schema needs installation before use.

Store each event as a single private JSON object outside this repository. Restrict the file and output to the authorized operator. Pass it through stdin to keep references out of command arguments. The site and action are explicit.

```sh
bench --site retail.example.test execute smartstock.subscriptions.record_from_stdin < /private/operator/event.json
bench --site retail.example.test execute smartstock.subscriptions.status
bench --site retail.example.test execute smartstock.subscriptions.history
```

## Example sequence

Each line below represents **one separate command input**. Replace all synthetic data before use. Operator IDs identify the responsible team member in the private operations log. The account running Bench is shared at the framework level, so preserve independent shell audit records. Use opaque references only, without personal data, payment credentials or bank details.

```jsonl
{"action":"enroll","revision":0,"operation_ref":"OP-001","operator":"OPS-1","plan":"retail","warehouse_limit":4,"grace_days":14,"through":"2026-12-31"}
{"action":"invoice","revision":1,"operation_ref":"OP-002","operator":"OPS-1","invoice_ref":"BILL-101","amount_cents":2500,"through":"2027-01-31"}
{"action":"payment","revision":2,"operation_ref":"OP-003","operator":"OPS-2","invoice_ref":"BILL-101","payment_ref":"RECEIPT-1","amount_cents":1000}
{"action":"payment","revision":3,"operation_ref":"OP-004","operator":"OPS-2","invoice_ref":"BILL-101","payment_ref":"RECEIPT-2","amount_cents":1500}
{"action":"change_plan","revision":4,"operation_ref":"OP-005","operator":"OPS-1","plan":"expanded","warehouse_limit":6,"grace_days":14}
{"action":"suspend","revision":5,"operation_ref":"OP-006","operator":"OPS-1","reason_ref":"CASE-10"}
{"action":"reactivate","revision":6,"operation_ref":"OP-007","operator":"OPS-1","reason_ref":"CASE-11"}
```

Read the current revision before each new action. A stale revision requires review and resubmission with current terms. If a response is lost, repeat the **identical** object, including its original operation reference and revision. The response reports `replayed` and the current summary. Conflicting reuse fails. Reference uniqueness ignores case. Use the original spelling when identifying an invoice for settlement.

- The contract is active through its final site-local calendar day. The next `grace_days` days permit expansion within the limit. The following day reports `expired`. No scheduled job is required.
- One open renewal invoice can extend the current term. A partial receipt reduces the outstanding balance. Full settlement extends the term. Overpayments and reused payment references fail. To withdraw a wholly unpaid invoice use `void_invoice` with the common four fields plus `invoice_ref` and `reason_ref`. Retain its original number in the external register.
- Reconcile disputed payments or reversals externally. No automated refund, chargeback or paid invoice correction is implemented. Escalate for a reviewed adjustment before any further billing changes. Never edit event rows to resolve a discrepancy.
- Manual suspension overrides settlement. Reactivation removes the manual hold and leaves the actual dates in force. Reducing the allowance below existing usage preserves existing warehouses. The limit immediately applies to adding a new one. Seasonal proration and a separate overage grace are outside this implementation.
- The only entitlement check is SmartStock's warehouse creation operation. Already enabled sites retain access to their existing work, including receiving, shelf setup, picking, sales, invoicing, export and recovery. The company user sees `warehouse_expansion_restricted` without plan, invoice or other-company counts.
- **Privileged bypass.** System Managers can create or enable a SmartStock Warehouse directly via the native DocType. Provisioning and database administration also bypass this application check. Restrict those rights to trusted operators and reconcile active warehouses against the contract after provisioning and before each renewal. Review these paths before relying on limits as a commercial enforcement boundary.

## Operational verification

The command and warehouse creation take the same database row lock for the site through the enclosing transaction. Locking reads recheck the event sequence and current active warehouse count. The command uses unique event numbers and operation references. The controller rejects ordinary insert, update and delete attempts. This protects the application path, with no claim of tamper resistance against database administrators.

Run the offline suite from the repository and the integration suite inside the migrated disposable fixture Bench.

```sh
python3 -m unittest discover -s tests_unit -p test_subscriptions.py
bench --site fixture-ci-a.smartstock.localhost run-tests --app smartstock --module smartstock.test_subscriptions
```

Before rollout, run concurrent creates under different company administrators with one free slot. Confirm one addition, one restriction and no orphaned native warehouse. Repeat two payment commands with the same revision and verify one receipt. Restore the synthetic site into an isolated destination, compare event order, balance, limits and effective dates, and repeat the last input. Check that the second tenant has no subscription events from the first. Preserve private evidence of the exact image, site configuration, transaction results and reviewer.
