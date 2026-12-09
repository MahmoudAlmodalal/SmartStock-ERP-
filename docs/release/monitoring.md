# Monitoring and alerts (9 December 2026)

Status: a plan. No alert exists yet and nothing is deployed. This lists what the application already records, so an operator can build the checks without new code, and what is missing.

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

- No alert sender, no on-call route and no dashboard.
- No health endpoint beyond `smartstock.runtime.ready`. Database connectivity and worker throughput are not reported by it.
- No log redaction test. Logs must not hold customer PII, session cookies or tokens; this is a rule, not a checked property.
- Recovery point and recovery time are not agreed with the pilot.

## Proposal (needs Mahmoud's decision)

Start with three alerts: failed or stuck accounting transfers, stale backup, and queue age. Send them to one named person during the pilot. Everything else is reviewed by hand in the pilot weekly check.
