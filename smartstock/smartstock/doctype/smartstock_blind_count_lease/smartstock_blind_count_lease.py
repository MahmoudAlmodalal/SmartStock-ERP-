from frappe.model.document import Document


class SmartStockBlindCountLease(Document):
    """Internal ephemeral lease. It stores no count or inventory amounts."""
