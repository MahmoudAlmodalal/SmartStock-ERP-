# Current stock documents

On an isolated fixture, add the reporting administrator's user ID to the site's
private `smartstock_export_grant_users` list. Reopen the company after switching
grants. An absent or malformed list keeps the buttons disabled. Requests require
active company membership, view-stock permission, membership management rights
and an explicit site export grant.

In Reports, use the XLSX or PDF button under current stock. These snapshots use
the stock CSV's query and warehouse and value permissions. The date filter
below them applies to the period report and ageing download only. The report
records company name and site time. Stock quantities include assigned shelves
and, for catalog managers, returns quarantine. Configured transfer buffers are
outside this shelf report.

`GET smartstock.api.v1.stock_report_document` accepts `company_id`, `format`
(`xlsx` or `pdf`) and `locale` (`de`, `en` or `ar`). The response includes the
requested scope, row count, file name, capture time and base64 document bytes.
The PDF limit is 1,500 rows and the XLSX limit is 50,000. Larger reports
fail without truncation. Existing CSV permissions remain unchanged.

Check a synthetic sale, pick and quarantine movement against the CSV and ERPNext
before relying on the totals. Confirm revoking the export grant denies the next
document request. The native fixture test is `smartstock.test_stock_documents`.

For company-wide stock viewers, the three configured transfer buffers
remain in on-hand stock and valuation throughout transit. The report
marks their units unavailable until release to a shelf. Ordinary assigned
employees retain their existing shelf scope.
