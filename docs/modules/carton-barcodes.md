# Carton barcodes for catalog products

Run the normal site migration to add nullable carton barcode and unit-count
fields to SmartStock Company Product. Existing unit barcodes remain unchanged.
To opt a synthetic company in, set the site configuration
`smartstock_carton_barcodes` to an object mapping that company's UUID to
the JSON boolean `true`. The feature defaults to off.

In Catalog, edit a product measured in pieces with no serial or batch
tracking. Enter a separate carton barcode and 2–999999 pieces, then save.
Clear both carton fields together to remove the mapping. Catalog managers
can configure one carton size per product. Archived products reserve their
identities. Disabling carton lookups keeps the mappings reserved.

The existing `get_product` response exposes the optional `carton` object to
catalog managers. Send its matching `revision` to `update_product` along
with `"carton":{"barcode":"BOX-20","units":20}`. A missing carton object
preserves the mapping. Send an empty barcode and zero units to remove it.
An editor with an old revision must reload before changing it.

To distinguish unit and carton scans, pass `packages=1` to the existing
`find_product_by_barcode` GET method. A carton match adds
`"scan":{"barcode":"BOX-20","unit":"carton","base_units":20}` to the
product response. The top-level barcode still identifies the stock unit.
Existing callers that omit the flag only resolve stock-unit barcodes.
A lookup neither posts stock nor changes a price. Individual tracking,
receiving, and checkout confirmations remain separate operations. Keep
serial and batch products on their individual tracking workflows.
