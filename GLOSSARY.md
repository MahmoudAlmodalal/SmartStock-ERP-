# SmartStock glossary

These terms describe how customer organizations operate SmartStock and how warehouse work affects inventory.

## Organization and access

| Term | Meaning |
|---|---|
| Tenant | An independent customer organization. Its people and companies belong to its own administrative and data boundary. |
| Company | A legal business entity inside a tenant. Each company has its own catalog, inventory and business records. |
| Membership | An active or inactive relationship between a user and a company, with a company-specific role. |
| Company owner | A member authorized to manage ownership for a company. Each active company retains at least one active owner. |
| Branch | An operational area of a company, assigned warehouses and employees; approval limits can be scoped to it. |
| Approval limit | The maximum amount a role may approve for an operation in a company or branch; unconfigured means not allowed. |
| Delegation | A time-boxed, revocable grant letting one member approve on another's behalf, capped at the delegator's limit. |
| Customer | The buyer or receiving party of a sales transaction. |
| Economic buyer | The person approving the SmartStock subscription. This responsibility carries no application permissions. |
| Design partner | A business evaluating SmartStock under agreed pilot terms in exchange for structured feedback. |
| Subscription conversion | The start of regular SmartStock service after the pilot under terms accepted by the economic buyer. |
| Paid retention | Continued production use by the warehouse after subscription conversion, backed by a subscription payment separate from the pilot fee. |

## Inventory and fulfillment

| Term | Meaning |
|---|---|
| Warehouse | A physical facility or operational area containing stock locations. |
| Storage location | A named position within a warehouse, such as shelf `40-10-2`. Location codes are unique within their physical warehouse. |
| On-hand quantity | Units physically recorded at a location, including usable, reserved and unavailable units. |
| Reserved quantity | Usable on-hand units allocated to an order or assembly requirement. |
| Unavailable quantity | On-hand units withheld from use, such as stock under inspection or in quarantine. |
| Available quantity | On-hand units minus reserved and unavailable units. |
| Staging location | The warehouse position for picked goods awaiting dispatch. |
| Pick list | The internal instructions for finding and collecting the items required for a job. |
| Product bundle | A sellable set whose separate components ship together. |
| Bill of materials | The component quantities required to produce one or more units of a finished item. |
| Shipment | Goods dispatched from company stock against an order, recorded by a Delivery Note. |
| Backorder | The unfulfilled quantity of an order line waiting for stock. |
| Quarantine | Stock held unavailable pending inspection or disposition. |
| Finished device | An assembled unit with a unique serial linked to its build, installed serialized components and sale. |
| Custom PC configuration | The component quantities chosen for one customer device. Release produces an order-specific bill of materials and reserves the parts. |
| Dead on arrival (DOA) | A component that fails inspection during assembly. The technician records the fault and moves the unit to quarantine. |
| Warranty period | The number of days of coverage from the invoice posting date. An installed part without its own period inherits the finished device’s period. |
| Sales invoice | The customer's billing document linked to the shipment. |

## Finance

| Term | Meaning |
|---|---|
| Net collections | Customer payments received during a period less cash refunded during that period. A credit note alone moves no cash. |
| Outstanding balance | The unpaid amount of an invoice after applied payments and credits. Excess payments and unapplied credits remain separate. |
| Gross profit | Sales revenue after discounts and credits, including billed freight and excluding sales tax, less the cost of goods sold net of returns. |
| Contribution after freight | Gross profit less the company's outbound and return carrier costs, net of carrier credits. Inbound freight included in stock value is already reflected in the cost of goods sold. |
