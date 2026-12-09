app_name = "smartstock"
app_title = "SmartStock"
app_publisher = "SmartStock"
app_description = "Warehouse operations on ERPNext"
required_apps = ["erpnext"]

doc_events = {"Stock Entry": {"before_validate": "smartstock.receiving.restrict_posting_identity"}}

scheduler_events = {"cron": {"*/5 * * * *": ["smartstock.accounting.scan", "smartstock.operations.scan", "smartstock.notifications.scan", "smartstock.amazon_sync.scan"]}}
