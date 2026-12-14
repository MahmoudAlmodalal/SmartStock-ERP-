app_name = "smartstock"
app_title = "SmartStock"
app_publisher = "SmartStock"
app_description = "Warehouse operations on ERPNext"
required_apps = ["erpnext"]

doc_events = {
    "Stock Reservation Entry": {"before_validate": "smartstock.assembly_posting.restrict",
                                "before_cancel": "smartstock.assembly_posting.restrict"},
    "Stock Entry": {"before_validate": ["smartstock.receiving.restrict_posting_identity", "smartstock.assembly_posting.restrict"]},
    "Serial and Batch Bundle": {"before_validate": ["smartstock.posting.restrict_bundle_identity", "smartstock.assembly_posting.restrict"]},
}
after_install = "smartstock.assembly_posting.provision"
after_migrate = ["smartstock.posting.ensure_bundle_permissions", "smartstock.assembly_posting.provision"]

scheduler_events = {"cron": {"0 0 * * *": ["smartstock.workspace.snapshot"], "*/5 * * * *": ["smartstock.accounting.scan", "smartstock.operations.scan", "smartstock.notifications.scan", "smartstock.amazon_sync.scan"]}}
