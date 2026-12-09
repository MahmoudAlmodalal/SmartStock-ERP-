# Monitoring and alerts (9 December 2026)

The optional operations scan queues email reminders for stale local backups, delayed jobs, and accounting or notification review. Configure and test the operator mailbox before relying on the alerts. [Finance and operations setup](finance-and-operations-setup.md)

## What the application records today

| Signal | Where | Query to alert on |
|---|---|---|
| Accounting transfers that need attention | `SmartStock Accounting Transfer`, field `status` | any row in `needs_check`, or `pending` older than 15 minutes |
| Notification rows that need attention | `SmartStock Notification`, field `status` | any row in `needs_check`, or `pending` older than 15 minutes |
| Import rows waiting for a person | `SmartStock Import Review`, open rows | open rows older than one working day |
| Stock correctness | ERPNext `Bin` against the stock ledger | `bin.actual_qty` differs from the ledger sum for any shelf |
| Membership and permission changes | `SmartStock Membership Audit` | any change to an Owner role outside business hours |
| Background jobs | ERPNext queue and scheduler | queue age above 10 minutes, scheduler disabled |
| Backups | `sites/SITE/private/backups/` | newest database backup older than the agreed recovery point |
| Errors | ERPNext Error Log, gateway and worker logs | repeated errors of the same kind in 10 minutes |

Exact doctype and field names must be read from the app before an alert is written; this table gives the signal, not the final query.

## Not built

- The email recipient is configurable. An on-call routing service and a monitoring dashboard are still pending.
- No health endpoint beyond `smartstock.runtime.ready`. Database connectivity and worker throughput are not reported by it.
- No log redaction test. Logs must not hold customer PII, session cookies or tokens; this is a rule, not a checked property.
- Recovery point and recovery time are not agreed with the pilot.
