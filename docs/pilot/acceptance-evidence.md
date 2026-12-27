# Warehouse pilot acceptance record

**Status: inputs pending.** No operator pilot, live accounting check, or production cutover is recorded here. Use the [pilot runbook](runbook.md) for the sequence and pause rules. Fill a copy of this record for each candidate build.

Use the [Finance worksheet](finance-acceptance.md), [language checklist](localization.md) and [measurement guide](assessment.md) with this record.

## Recent verified development builds

[`012a83f` on the development branch](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49969715343) passed 349 Frappe tests, 243 of 243 browser checks against ERPNext, 20 synthetic PDF checks, and a restore onto a second disposable site on December 17, 2026. These are engineering checks. No retailer data or production system was used, and the pilot decision remains unchanged.

[`cbfcd74` on the development branch](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49637436524) passed 342 Frappe tests, 194 of 194 browser checks against ERPNext and a restore onto a second disposable site on December 15, 2026. It verified 20 synthetic PDFs, including Arabic and English invoices that retained the original serial, quantity and agreed amount after a catalog price change. Physical printing, operator review and Finance sign-off remain open. See the [localization acceptance checklist](localization.md).

The earlier [`c07193a` fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49483944029) matched serial receipt, dispatch and return timestamps to the ERPNext ledger. Its restore verified two receipt-line links on one native supplier invoice, one price-proposal record, one put-away and its original transfer, and two native serial-to-lot links. It did not post a supplier payment or contact a live Finance system.

The browser smoke run does not satisfy [latency acceptance under a representative workload](performance.md). The offline checker is ready to evaluate a capture, but no retailer-sized run or pilot result is recorded here.

### Assigned picking on an Arabic phone: read-only fixture

[The dedicated disposable ERPNext fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49731146332) started with one reserved order. The supervisor issued a short-lived code for the selected order. On the Arabic phone viewport, the assigned employee saw the exact SKU and shelf; an unknown code and an ordinary viewer were refused. Leaving the preview hid it, and returning fetched it again. The supervisor countdown refreshed after returning and hid the expired code without issuing a new one.

[The follow-up ERPNext check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49989682217) paused the recheck on the Arabic phone viewport: it showed the waiting message, hid the previous shelf and read the same code once before restoring the current shelf. A separate local mock-browser check exercised a failed read and manual retry. See [the fixture phone instructions](runbook.md#recheck-assigned-pick-shelves-on-the-fixture-phone).

This proves a preview and code handoff only. The dedicated test posted no pick, dispatch, stock movement or order write. It does not prove an employee can complete a pick through staging or replace the [assigned-staff pilot checks](v1-entry-checklist.md#assigned-staff-picking-separate-from-the-timing-smoke).

### Supplier purchasing and freight

| Verified on disposable ERPNext fixtures | Not established for the retailer |
|---|---|
| [Price approval](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49326970726) by someone other than the requester changed the rate only on a later receipt. [Quantity preview](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49336659279) showed one of two received units at EUR 10.00 without posting a bill or moving stock. | Approved supplier master data and accounting destination, full partial-bill and credit workflow, and a trial using real redacted supplier documents. |
| [Native receipt valuation before dispatch](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49350323499) allocated EUR 60 as EUR 36 and EUR 24. Stock rose from EUR 1,040 to EUR 1,100, with ten units and original receipt amounts unchanged. | The existing Material Receipt and non-stock invoice are not compatible voucher targets. The native Purchase Receipt exercise did not change the operational route or approve a workaround for historical receipts. |
| [Late freight after a FIFO dispatch](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49352985745) reconciled the posted delivery after its native valuation reposts completed. Cost of goods sold rose from EUR 200 to EUR 212, and eight remaining units from EUR 840 to EUR 888. The isolated test created no purchase invoice or payment. | Live valuation policy, physical lot traceability, independent Finance approval, and atomic duplicate protection covering a lost response and simultaneous submissions. |
| [Mixed native supplier receipt](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49379392319) put five accepted units on A-01 and one rejected unit in an unmapped native warehouse. An assigned employee saw five available; allocation for six left one short. The accepted-only receipt checker refused the mixed document. | A designated quarantine workflow, visibility for authorized staff, handling of replacement deliveries and supplier credits, and independent warehouse and Finance acceptance. This test did not switch SmartStock receiving to native Purchase Receipts. |

The accepted-only native receipt check compares the full received count with the accepted stock quantity and requires the original receipt child's exact posted stock movement. It stops on missing or conflicting evidence. This is read-only and does not tell Finance how many units remain available to bill.

These are engineering checks, not pilot sign-offs. See also the [incoming hold and put-away pilot check](incoming-putaway.md). The [supplier invoice notes](supplier-invoice-reconciliation.md) keep receipt, bill and freight validation separate.

### Order profitability: disposable delivery and carrier evidence

These are engineering checks, not Finance approval or evidence from a retailer. They do not establish a live carrier mapping, a published SmartStock margin screen, or the accounting destination. The accepted [profitability and reconciliation requirements](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/20#issuecomment-7691650428) distinguish these checks from operator and Finance sign-off.

| Exact synthetic evidence | Verified result |
| --- | --- |
| [Single delivery matched to both native ledgers](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50536826938) | The delivery's stock value fell by EUR 20 and the posted cost of goods sold was EUR 20. The private read did not create or change a voucher. |
| [Split delivery source check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50540134246) | Two posted delivery notes account for all three original units. Both registered shipments and each native line must match; this check reads no money. |
| [Split delivery cost from both posted ledgers](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50542833365) | EUR 20 and EUR 10 reconciled separately on the stock and accounting ledgers. Removing one GL result from the read made the aggregate unavailable; it did not return a partial cost. The adapter remains internal and fixture-only. |
| [Physical return into quarantine and approved restock](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50546091914) | The original delivery detail, posted return and both sides of the transfer to the approved shelf matched. Before approval the scope was refused; omitting the transfer movement also made it unavailable. The check did not read returned cost or change stock. |
| [Accepted return cost from its own posted ledgers](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50549113682) | A separate EUR 10 physical-return example credited goods cost and debited inventory in the native ledgers. The reader did not use its warehouse transfer or customer price credit. With the return GL unavailable, the reader returned no amount. The accepted restock and original delivery were verified first. |
| [Whole order cost net of one approved return](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50550477959) | In the smaller split fixture, EUR 30 outbound cost less EUR 10 verified return cost gave EUR 20 net. The internal reader withheld every amount when the posted return GL was missing. This is separate from the larger carrier and revenue fixture. |
| [Two posted buyer invoices and the exact non-stock credit](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50556085809) | The reader matched both delivery quantities to their exact invoice lines and verified the credit against the approved return and original invoice item. It read no money, rejected unproved scope and did not write records. |
| [Goods-only revenue reconciled to the native general ledger](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50557290226) | Two split invoices and one linked buyer credit left EUR 20 net goods revenue, excluding EUR 2 sales tax. The invoice, credit, revenue, tax and receivable postings reconciled. Removing the credit GL from the read withheld all totals; the reader posted nothing. This smaller case has no buyer-billed freight. The run passed 381 Frappe tests, 337 browser checks and restore. |
| [Approved billed-freight source on both buyer invoices](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50559622987) | The private reader matched the exact non-stock line and separate income account on each invoice. The goods credit did not refund freight. An unapproved mapping or a freight line linked as delivered goods was refused. No monetary fields were read by this source check. |
| [Separately posted retained freight and sales tax](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50560862475) | EUR 20 goods plus EUR 20 retained freight gave EUR 40 net revenue, excluding EUR 4 sales tax. When the test moved the freight posting into the goods income category without changing total income, the entire revenue result was withheld. The disposable run passed 382 Frappe tests, 337 browser checks and restore. |
| [Exact native gross profit for the same split order](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50562368119) | EUR 40 verified revenue less EUR 20 net goods cost yielded EUR 20 gross profit (50%). Missing revenue or cost evidence withheld gross profit. Carrier expense was not assumed to be zero, and contribution was not returned by this read. |
| [Separate posted carrier expense and payable matched to reviewed bill lines](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50565157624) | In a separate disposable fixture, exact carrier bills totaled EUR 16, less one linked EUR 2 debit note, or EUR 14 net. A missing required credit withheld the carrier total; a same-supplier credit tied to a different bill could not qualify. The reader did not post money or stock. |
| [Verified contribution for the same registered split order](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50566456752) | EUR 20 gross profit less EUR 14 verified carrier expense left EUR 6 contribution (15% of EUR 40 net revenue). Omitting the carrier debit-note expense entry from the read withheld carrier cost and contribution but kept the verified gross result. The disposable run passed 382 Frappe tests, 337 browser checks and restore. |
| [Posted carrier charges and a linked debit note](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50541369890) | EUR 220 net revenue, EUR 22 tax, EUR 120 net goods cost and EUR 100 gross profit. Actual carrier costs were EUR 16 and contribution after freight was EUR 84. The EUR 2 linked carrier debit note reduced freight to EUR 14 and raised contribution to EUR 86 (39.09%). Another bill's unrelated credit did not count, and neither stock nor goods cost changed. |

The [signed-in permission and order-scope check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50577700863) verified that a Viewer received neither the approved order reference nor any profitability figures. An authorized reviewer could read the approved order but not a different order. The same run passed 382 Frappe tests, all 342 native browser checks, and the disposable restore.

The [tab privacy check on ERPNext](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50579047734) simulated leaving the page. It removed the figures without an automatic request. A deliberate read of the same approved order returned the verified EUR 6 profit after freight. The workflow passed 382 Frappe tests, 343 native browser checks and restore.

The [disposable restore settings check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50580192821) confirmed that both profitability rehearsal settings were absent before backing up the source and after restoring the target. The run passed 343 native browser checks and reported an empty restored queue. It verifies that the rehearsal stayed off, not that a production backup or retailer ledger is approved.

The carrier run passed 376 ERPNext tests, 337 browser checks and an isolated backup/restore. See [how to reconcile the disposable profitability fixture](../release/finance-and-operations-setup.md#reconcile-the-disposable-profitability-fixture) for which source proves each figure.

### A different recorded label during an assembly inspection

[The disposable ERPNext browser run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50026641000) simulated a different recorded label in the inspection read while a checklist was open. The old observations could not be saved. Starting a new check used the recorded label and blank fields; neither the refresh nor restart wrote an inspection. All 252 browser checks and the second-site restore passed. See [how to handle a different label](runbook.md#if-a-different-device-label-appears-during-assembly-inspection). The test did not record a second technician's observation or release a shipment from the simulated result.

### Customer portal search after an interrupted read

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50021224926) opened the native customer portal for a granted synthetic account and interrupted the order read. It showed neither partial list as a result. Retrying fetched orders and repairs for the same account and term without any write from the portal. The synthetic grant was removed after the check. All 251 browser checks and the second-site restore passed. See [how to retry a portal search](runbook.md#retry-an-interrupted-search-in-the-customer-portal).

A separate local Arabic-phone browser test simulated an empty second page of repairs. **Previous** returned to page one using only repair-list reads for the same account, without reloading orders or writing records. That behavior was checked against the mock API, not with ERPNext repair paging. The [disposable ERPNext regression run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50023419606) passed all 251 existing browser checks and the second-site restore.

### Report summary after a failed read

[The disposable ERPNext browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50005473997) loaded the report, then simulated two responses in the browser without changing permissions. A temporary error kept the previous period and figures visible. An explicit refusal cleared the summary and removed the ageing export control. All 249 browser checks and the second-site restore passed. See [how to check the reporting period after a read failure](runbook.md#check-the-reporting-period-after-a-read-failure).

### Arabic keypad quantities in a shared receiving draft

[The disposable ERPNext check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50031204092) rejected a fractional Arabic keypad entry, then read **١** as one whole unit for the selected serialized item. Saving recorded one draft line, not a stock movement. All 253 browser checks and the second-site restore passed. See [how to enter a quantity with an Arabic keyboard](runbook.md#enter-a-shared-receiving-quantity-on-an-arabic-keyboard).

### Recent stock movements on the Dashboard

The [isolated ERPNext movement exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50452028008) used the assigned receiver's posted receipt to verify the Dashboard SKU, warehouse, shelf and signed quantity against the ledger response. The [follow-up shelf exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50453669795) opened exactly one shelf in the same company and its matching warehouse, using the same assigned actor. It passed 369 Frappe tests, 316 browser checks and the second-site restore. A [455-check mock browser run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50456467050) held the movement read and confirmed that the Dashboard shows loading until an empty result is returned. These checks neither broadened the receiver's permissions nor used live warehouse data. See [checking a recent stock movement](runbook.md#check-a-recent-stock-movement-from-home).

### Arabic keypad quantities in a direct shelf receipt

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50033972999) rejected **٣٫٥** before confirmation, then posted **٣** as three whole units after explicit review and confirmation. After a lost reply and page reload, retry returned the original movement. The ledger gained one movement and the selected shelf gained three units. All 254 browser checks and the second-site restore passed. See [the direct receiving steps](runbook.md#enter-a-direct-receiving-quantity-on-an-arabic-keyboard).

### Arabic keypad quantities in manual picking

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50036022096) blocked a fractional quantity and a quantity greater than the reservation, then confirmed **١** as the one reserved unit. All 254 browser checks and the second-site restore passed. In the local mock browser, **٣** staged three of five reserved units and left two open; a fractional or above-reservation entry could not be confirmed, and an all-zero pick stayed disabled. See [how to enter collected quantities](runbook.md#enter-a-collected-quantity-on-an-arabic-keyboard).

### Arabic keypad quantities in repair approval and issue

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50038393069) rejected a fractional approval quantity and blocked an issue above the approved amount. Keypad input recorded approval for one part without a stock movement or invoice. Issuing one approved unit and replaying after a lost reply left one issue; refreshing history did not send it again. All 255 browser checks and the second-site restore passed. See [the separate approval and issue steps](runbook.md#enter-a-repair-part-quantity-on-an-arabic-keyboard). This did not test live customer consent or permit production repair posting.

### Arabic keypad minutes in a repair activity

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50069128642) recorded exactly 30 minutes from Arabic keypad input. Fractional, zero, and over-limit entries were blocked. When the save response was hidden, retry returned the original activity with no extra labor cost or stock movement. All 351 Frappe tests, 259 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. See [recording repair time on an Arabic keyboard](runbook.md#record-repair-time-on-an-arabic-keyboard).

### Arabic keypad gross limit for repair consent

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50090285976) sent exactly 96.50, read back the same gross limit, and did not create an invoice or a new stock issue. A parts-only warranty approval recorded zero, and ambiguous grouping and overprecision were refused. All 352 Frappe tests, 261 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. See [entering the amount authorized by the customer](runbook.md#record-the-customer-approved-repair-limit-on-an-arabic-keyboard).

### Enter an exact sales price with an Arabic keypad

[The disposable ERPNext browser exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50112477354) saved **١٥٫٥٠** as 15.50 and used that exact rate in a two-unit quote totaling 31.00. The browser refused fractional cents, ambiguous grouping, and zero. It passed 352 Frappe tests, all 265 browser checks, 20 synthetic PDFs, and the isolated restore. See [entering a price list rate](runbook.md#enter-a-price-list-rate-on-an-arabic-keyboard). These are synthetic prices, not an approved retailer price list.

### Enter exact catalog prices with an Arabic keypad

[The disposable ERPNext browser exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50117339836) entered **٥٫٠٠** for the approved receipt rate and **۱۵٫۵۰** for the selling rate of a test SKU. Ambiguous grouping blocked saving. Reopening the product showed the distinct exact values 5.00 and 15.50. All 352 Frappe tests, 266 browser checks, 20 synthetic PDF checks, and the isolated restore passed. See [entering catalog rates](runbook.md#enter-receipt-and-selling-rates-in-the-catalog). A missing optional receipt rate can remain blank for a product that has never had one; the editor does not invent a value.

### Enter agreed supplier rates with an Arabic keypad

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50114959485) saved exact 10.00 and 5.00 unit rates for different SKUs. It entered **١١** as a price proposal for three outstanding units only; the existing rate stayed in place until approval, and the original partial receipt retained its posted rate after approval. All 352 Frappe tests, 265 browser checks, 20 synthetic PDF checks and the isolated restore passed. Local parser checks also preserved four decimal places without rounding and rejected extra precision, zero, and ambiguous grouping. See [entering a supplier rate](runbook.md#enter-agreed-supplier-rates-on-an-arabic-keyboard). No supplier was contacted and no funds were transferred.

### Recover a supplier payment entry after an interrupted reply

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50101978162) registered a 1.25 allocation against a synthetic 5.00 purchase invoice, then hid the accepted response. An exact order read found the original payment entry and 3.75 outstanding without recording another entry. No funds were transferred. All 352 Frappe tests, 264 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. The local test also verified that only the exact reference, amount and invoice can confirm the original allocation. See [checking a supplier payment entry](runbook.md#check-a-supplier-payment-entry-after-an-interrupted-reply).

### Match posted supplier allocations after restoring a backup

[The disposable ERPNext restore](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50108858712) matched one posted test allocation against its original supplier order and purchase invoice. It passed 352 Frappe tests, all 264 browser checks against ERPNext, and 20 test PDF checks. Matching allocation counts or payment totals alone are not enough: the check compares a fingerprint of the original invoice and order links, allocation amount, and payment record. It logs only the number of matched allocations, not payment details. No real payments were made.

### Recover a supplier invoice after an interrupted reply

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50098630359) submitted one 5.00 synthetic supplier bill from Arabic keypad input and hid the accepted response. An exact order read recovered the original ERPNext Purchase Invoice without a second bill or a payment. All 352 Frappe tests, 263 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. The separate mock covered the reference-only outcome: one exact read recovered the original reference without another write. See [checking a supplier invoice after an interruption](runbook.md#check-a-supplier-invoice-after-an-interrupted-reply).

### Recover a repair invoice after reloading the same tab

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50105345353) recovered the original test invoice after a reload using only the saved repair visit reference, one exact read, and no second invoice request or stock movement. Local browser tests also blocked the invoice request when the reference could not be stored, and required review of a blank fee after a reload revealed that the original write never arrived.

### Recover a repair invoice after an interrupted reply

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50096173018) issued one synthetic ERPNext repair invoice for a service fee of 80.25 before hiding the response. An exact visit read recovered the original invoice without a second invoice request or stock movement. All 352 Frappe tests, 262 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. The separate local mock also dropped the request before it reached the server: a negative read did not resend it, and the explicit retry reused the original amount and request. See [checking the repair invoice after an interruption](runbook.md#check-the-repair-invoice-after-an-interrupted-reply).

### Arabic keypad service fee for a repair invoice

The local mock browser sent exactly 80.25 when the user entered Arabic keypad digits and did not send invalid amounts. [The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50092765241) verified a net fee of 80.25 and a gross amount of 96.30 with synthetic tax. A limit of 96.29 prevented posting; equivalent amounts returned the original invoice and a changed rate was refused. No stock entry was created. All 352 Frappe tests, 261 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. The native fee/cents check is a server fixture, not a live accounting test. See [entering the repair service fee](runbook.md#enter-a-repair-service-fee-on-an-arabic-keyboard).

### Arabic keypad hourly costs for repair labor

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50087826653) recorded an hourly cost of 62.50 and an internal labor total of exactly 31.25 for 30 minutes. After the response was interrupted, retry returned the original activity without another charge or stock movement. All 352 Frappe tests, 260 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. See [recording repair time and its hourly cost](runbook.md#record-repair-time-on-an-arabic-keyboard).

### Arabic keypad quantity in a manufacturing release

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50040843064) blocked a fractional quantity before release, then scheduled one unit on the selected site date from **١**. The plan read was interrupted after the release. Choosing **Reload the plan** reopened that work order without another release. All 256 browser checks and the second-site restore passed. See [the manufacturing quantity and retry steps](runbook.md#enter-a-manufacturing-work-order-quantity-on-an-arabic-keyboard).

### Recover an acknowledged manufacturing release after refreshing the browser

The [disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50440907327) interrupted the planning read after one confirmed release, then refreshed the same browser tab. The same work-order reference and dates reappeared. Choosing **Reload the plan** sent one read and no second release; the original order still had zero units produced. A failed read for another period kept the verified order and its dates visible until a new read succeeded. All 369 Frappe tests, 311 browser checks and the second-site restore passed. A separate local test verifies that blocked browser storage retains the original request reference for an explicit retry. See [manufacturing plan recovery](runbook.md#manufacturing-plan-after-a-confirmed-release).

### Workstation capacity warnings in manufacturing planning

[The isolated ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50445451390) read 90 scheduled minutes against 60 recorded minutes, 30 scheduled minutes against zero, and an exactly full station at 60 of 60 minutes on the same site day. The first two displayed different warnings and the exactly full station did not. The browser did not issue another work order and the original work order remained unproduced. All 369 Frappe tests, 313 browser checks and the second-site restore passed. This validates the display of fixture data, not a live staffing schedule. See [reviewing manufacturing station capacity](runbook.md#review-manufacturing-station-capacity).

### Filter manufacturing work orders within the displayed period

The [mock browser exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50447360656) searched the same plan by SKU and work-order number without a new read or release. The displayed period and workstation totals remained unchanged. All 453 mock-browser checks passed.

### Arabic keypad values in a replenishment rule

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50043442421) blocked a stock target equal to the minimum, then saved **١١**, **٢٣** and **۴** as a minimum of 11, a target of 23 and four supplier lead days. The rule was read back for the same SKU outside the first Catalog page. All 256 browser checks and the second-site restore passed. See [the replenishment rule steps](runbook.md#enter-a-replenishment-rule-on-an-arabic-keyboard).

### Arabic keypad quantities in a sales quote

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50046081542) blocked a fractional value and staged **٢** as one line of two units, which stayed intact when the product search changed. After the quote reply was lost, retry returned the same quote without a duplicate. All 256 browser checks and the second-site restore passed. In the local mock browser, a fractional input restored blank rather than being rounded, and **۷** restored as 7. See [the quote entry steps](runbook.md#enter-a-quote-line-quantity-on-an-arabic-keyboard).

### Arabic keypad order-line limit

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50048244340) blocked saving the profile with a fractional order-line limit. The valid keypad entry **٥٠٠** was sent as 500 and remained 500 after reload, with the dispatch preference intact. All 256 browser checks and the second-site restore passed. See [how to enter the order-line limit](runbook.md#set-the-order-line-limit-on-an-arabic-keyboard).

### Company profile settings saved together

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50050836006) verified that the profile form saves company details, the dispatch preference and the order-line limit in one request. The Frappe integration test rejected invalid values without changing any of those settings or their audit records. All 257 browser checks and the second-site restore passed. See [the company profile settings steps](runbook.md#save-company-profile-settings-together).

### Company settings stay closed until the first read succeeds

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50053340501) interrupted the initial company-profile read. Profile editing stayed closed while members were still listed. Retry read the same company, restored its recorded settings and did not send a profile save. All 258 browser checks and the second-site restore passed. See [how to reload company settings before editing](runbook.md#reload-company-settings-before-editing).

### Checking company settings after an interrupted save response

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50055472987) interrupted the browser reply after the profile save. The form prevented another write while the result was uncertain. Checking the saved settings read the same company, matched the recorded values and did not repeat the save. All 258 browser checks and the second-site restore passed. See [how to check saved company settings](runbook.md#check-company-settings-after-a-lost-save-reply).

### An older company-profile draft does not overwrite current settings

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50059097304) used two snapshots of the same company profile. The Frappe test rejected a save based on the older snapshot without changing the current profile or its audit history. An explicit edit based on the current snapshot then saved successfully. The browser suite also verified a lost reply could still be checked without another write. All 258 browser checks and the second-site restore passed. See [how to review settings changed elsewhere](runbook.md#review-company-settings-changed-in-another-tab).

### Arabic keypad quantities in supplier order and partial receipt

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50061261274) read **٤** as four units in a supplier-order draft and replayed the same order after an interrupted reply. A separate partial receipt read **۲** as two units and replay returned the existing stock entry, with no second delivery posted. All 258 browser checks and the second-site restore passed. See [the supplier quantity steps](runbook.md#enter-supplier-order-and-partial-receipt-quantities-on-an-arabic-keyboard).

### Arabic keypad quantity in a split shipment

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50064516433) rejected a fractional and an excessive shipment quantity, then dispatched exactly one unit from **١**. After losing the response, retry returned the same delivery note. The next delivery contained only the one remaining unit. All 258 browser checks and the second-site restore passed. See [the split-shipment quantity steps](runbook.md#enter-split-shipment-quantities-on-an-arabic-keyboard).

### Acknowledged supplier draft and a delayed order list

The frontend regression delays an older supplier-list response until a new draft is acknowledged and visible. Before the fix the delayed response removed the row. With the fix it leaves the original draft and current purchasing options intact without repeating the creation request. [The disposable ERPNext regression suite](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50084914904) passed all 352 Frappe tests, 259 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore. It also confirmed that a retry returned the original supplier draft and verified the existing receipt and return paths. The forced response-order check is local; the native suite exercises normal supplier creation, receipt and return.

### Arabic keypad measurements in a carrier quote

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50082258724) confirmed that the server sent the exact four measurements and their units to a fake quote adapter without making a label purchase or requesting a transaction. A measurement with too many decimals was rejected before reaching the adapter. All 352 Frappe tests, 259 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. The separate mock browser check submitted a quote for 1.5 kg and verified no purchase request. This is not live-provider acceptance. See [entering parcel measurements](runbook.md#enter-parcel-measurements-on-an-arabic-keyboard).

### Arabic keypad quantity in a selected supplier invoice preview

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50079280457) previewed one of two received units at the original rate of 10.00 EUR without posting a supplier invoice or moving stock. Zero, fractional, or excessive quantities triggered no preview request. After isolating the independent return fixture's persisted draft, all 351 Frappe tests, 259 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. See [previewing received supplier units on an Arabic keyboard](runbook.md#preview-received-supplier-units-on-an-arabic-keyboard).

### Arabic keypad quantity in a direct stock count

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50074521009) saved exactly 499 units for an SKU outside the first Catalog page. A blank or fractional count could not be submitted. Replay after the lost response returned the original count and ERPNext stock entry. After adjusting the independent supplier fixture to wait for its exact refreshed draft, all 351 Frappe tests, 259 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. See [entering a direct count on an Arabic keyboard](runbook.md#enter-a-direct-stock-count-on-an-arabic-keyboard). This is separate from blind counts, independent recount, and approval.

### Return item lookup and shipment switch

The [disposable ERPNext return read](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50674082158) interrupted the lookup for an invoiced synthetic order. Selecting its items again read the same order and exposed the one returnable unit. Neither attempt reloaded the order list or submitted a return. All 362 real-backend browser checks and the isolated restore passed.

In the [two-shipment browser regression](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50675648965), the first shipment had a quantity entered. Failing to open the second removed the first shipment's form. Retrying opened only the second shipment with a fresh selection; no return was sent. This was a mock-browser failure simulation, not an operator or Finance sign-off.

The [exact-response check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50677181991) kept the editable form closed when a successful mock response named a different shipment. The disposable ERPNext suite verified the matching company, order and shipment scope and passed 385 Frappe tests, 362 browser checks and an isolated restore. These reads do not authorize return posting or billing. See [the shipment read and recovery steps](runbook.md#reopen-return-items-for-the-correct-shipment) and [the pre-billing acceptance gate](v1-entry-checklist.md#one-of-two-serialized-units-returned-before-billing).

### Arabic keypad quantity in a selected return

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50066855464) posted exactly one selected unit to quarantine from Arabic keypad input. An invalid quantity blocked the whole submission; replay returned the original quarantine voucher. All 351 Frappe tests, 258 real-backend browser checks, 20 synthetic PDF checks, and the isolated restore passed. See [how to enter a selected return quantity](runbook.md#enter-selected-return-quantities-on-an-arabic-keyboard).

### Direct receiving balances after a filtered search

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50586812361) held the unfiltered Receiving response after a filtered Stock search. The previous figures stayed hidden while the request was pending; the correct quantity appeared only after the fresh read. The run passed all 346 native browser checks and the isolated restore. This is engineering evidence, not a retailer's operator sign-off.

[The follow-up temporary-outage check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50588086939) kept the already verified product and shelf selectable and preserved the operator's entered quantity on retry. No receipt was submitted. All 347 native browser checks and the disposable restore passed.

[The Receiving balance notice check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50589393825) displayed the temporary warning and Retry beside the balances, not beside the receipt form. The checked product, shelf and unsent quantity were unchanged. The same run passed all 348 native browser checks, 20 synthetic PDFs, and the isolated restore.

### Opening shared receiving after an interrupted read

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49994061527) interrupted the first read of a shared delivery. The line editor and confirmation stayed closed. **Retry** loaded the same company, warehouse and delivery without writing a line. The later, separate draft exercise saved a serialized draft without posting stock. All 247 browser checks and the second-site restore passed. See [the first-read retry in the runbook](runbook.md#retry-the-first-read-of-a-shared-delivery).

### Reloading an acknowledged shared receiving draft

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49999759490) saved a serialized draft line, then interrupted the list read. SmartStock showed that the change was saved and kept editing and stock confirmation disabled. **Retry** loaded the same delivery, showed exactly one draft line and did not repeat the save or change either shelf's stock ledger. All 248 browser checks and the second-site restore passed. See [the runbook for an acknowledged save](runbook.md#reload-a-shared-delivery-after-the-line-was-saved).

[The follow-up ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50591805047) withheld the editor and confirmation when the initial list was incomplete. It then repeated the check after an acknowledged draft change: the malformed read did not reopen the editor or resend the saved draft. All 351 native browser checks and the disposable restore passed.

[The shared editing check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50592952750) showed a newer revision while a fixture operator was editing. The operator's input stayed visible, save was disabled, and the earlier edit sent no write. All 352 native browser checks and the disposable restore passed.

[The acknowledged-revision check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50594312235) returned an older empty list with a successful response. The previously acknowledged draft stayed protected until a read showed the saved revision. The run passed all 353 native browser checks, 20 synthetic PDFs and the isolated restore.

### Reading an acknowledged shared stock posting

[The disposable ERPNext browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50596998193) confirmed one synthetic line and then deliberately read a stale draft. SmartStock kept the editor and confirmation disabled. **Retry** read the same delivery and displayed the posted line only after the exact ledger movement appeared. The independently scoped receipt lookup matched that same movement, with one stock confirmation sent. All 354 native browser checks, 382 Frappe tests, 20 synthetic PDFs and the disposable restore passed. This is engineering evidence, not operator or Finance sign-off. See [the shared receipt recovery procedure](runbook.md#check-a-shared-receipt-after-stock-confirmation).

[The follow-up fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50598151670) also supplied the correct delivery line with a different movement identifier. The editor stayed closed until the exact acknowledged movement appeared. That run passed all 355 native browser checks, 20 synthetic PDFs and the disposable restore.

[The reference display check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50599207029) confirmed that the posted line displays the genuine receipt reference after verification. The draft and the deliberately mismatched reply did not display a reference, and the fixture recorded only one confirmation request. The run passed all 356 native browser checks, 382 Frappe tests, 20 synthetic PDFs and the disposable restore.

### A shared stock confirmation whose reply was lost

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50600544160) recorded one fixture receipt, withheld the confirmation reply, and made the first list read show both lines as unposted. SmartStock did not claim success or send another confirmation. **Retry** read the original receipt, and the other line stayed unposted at its previous revision. The run passed all 357 native browser checks, 382 Frappe tests, 20 synthetic PDFs and the disposable restore. See [the shared receipt recovery procedure](runbook.md#check-a-shared-receipt-after-stock-confirmation).

[The pending reference exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50602175064) showed the original operation reference while the confirmation was unresolved, then removed it when the actual receipt was read. It kept one stock confirmation and left the next line unposted. All 358 native browser checks, 20 synthetic PDFs and the disposable restore passed. This verifies the operator's screen on a disposable fixture, not a separate supervisor's sign-off.

### Syncing queued receiving drafts after reconnect

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50603750733) queued two receiving drafts offline, then synced them on reconnect. SmartStock kept confirmation closed when a read omitted one saved line and again when both line IDs appeared but one reference was different. **Retry** loaded both original drafts without confirming stock or resending them. All 360 native browser checks, 382 Frappe tests, 20 synthetic PDFs and the disposable restore passed. See [the reconnect procedure](runbook.md#check-queued-receiving-drafts-after-reconnecting).

### Matching a reported operation in a separate supervisor session

[The disposable ERPNext exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50605063766) used two lines with identical SKU, shelf and quantity. A separately signed-in supervisor matched the original operation reference to the one recorded receipt and found no verified receipt for the other line. The supervisor check made no writes, and the original actor's standalone lookup stayed restricted. All 361 native browser checks, 382 Frappe tests, 20 synthetic PDFs and the isolated restore passed. This verifies the synthetic handoff, not operator or Finance sign-off. See [the supervisor procedure](runbook.md#match-a-reported-receipt-as-the-receiving-supervisor).

[The recheck exercise](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50606660435) then showed the supervisor a newer list naming a different movement. The previously checked receipt reference disappeared. An explicit read recovered the original verified movement without a second confirmation. All 361 native browser checks, 382 Frappe tests, 20 synthetic PDFs and the isolated restore passed.

### Recovering a saved product draft

[The disposable ERPNext check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49982407169) interrupted the read of a saved product draft. **Reload saved draft** read the same company's workspace and restored the saved SKU without creating a product or writing a workspace preference during the retry. All 246 browser checks and the second-site restore passed. A separate local browser check with a mock API verified that newer form edits and a different saved draft are both preserved without a write. See [draft recovery in the runbook](runbook.md#recover-a-workspace-draft-after-a-failed-read).

### Membership edits after an interrupted read

[The disposable ERPNext check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49976091023) saved a synthetic member change, interrupted the member-list reload, and verified that another change could not be sent from the stale list. **Retry** read the recorded state within the same company without repeating the mutation. The exercise restored the fixture user's role and active status. All 245 browser checks and the second-site restore passed; no live membership was changed.

### Replenishment rule editing after a read failure

[The disposable ERPNext browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49747272725) interrupted the rule-list read after a fixture stock count. The unsaved minimum stayed in the form, Save and Remove remained disabled, and Retry read the updated availability without saving or deleting a rule. The component test separately verified that only an explicit Save after recovery sends the edited threshold.

For operator practice, record which values are still unsaved after recovering the list. Compare them with the intended thresholds before saving; a successful retry is a read, not a confirmation that edits were saved.

[The acknowledged-removal check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49956935082) covered a different case: ERPNext saved the removal, but reading the rule list immediately afterward failed. Once SmartStock says the change was saved, use **Retry** to reload the rules. The selected SKU stays in the form, but the old supplier and thresholds clear after the read confirms the rule is gone. Do not remove it again. The disposable fixture recorded one removal, then a same-company read; 240 of 240 browser checks and the restore passed.

### Order import and operator recovery

| What to exercise | Verified on disposable ERPNext fixtures |
|---|---|
| Prepare the seller file | Download the blank CSV template or choose an existing CSV or TSV. [Choosing a file did not submit it](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49046944594); [an empty template was refused without an import audit entry](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49050555945). |
| Preview before saving | A preview did not save an order, open a review or add an audit entry. [The preview reported 102 problems while listing the first 100](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49048776587). The [affected order reference](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49057591590) appeared with the row when recognized. |
| Recover a lost acknowledgement | Keep the seller account, marketplace and file unchanged. Preview the same file before sending it again. [After the save response was hidden, preview counted the order as already imported and left one order](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49056596810). |
| Import from two sessions | [Submitting the same synthetic file simultaneously](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49054963644) returned one new order and one duplicate result; the database held one order and one open review. |
| Find and follow up | [Paging reached 101 synthetic orders](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49039581135); [the full reference and status filter worked together](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49043243755). [All 102 saved reviews were reachable](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49049635381), and the [review refresh test](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49059281361) refreshed the review page without reloading the orders. |

These checks do not approve the real seller export. Use a redacted sample to confirm its headers, SKU mappings and quantities, then have the operator review the exceptions before the pilot.

| Rehearsal safeguard | Fixture evidence | Still needed for the pilot |
|---|---|---|
| Opening balances and values | [`2f0cdf4`](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49000960214) posted exact opening balances in ERPNext. Retrying the same input reused the posted reconciliation; changed input was refused. | Operator and Finance compare approved quantities and values against the physical count and approve the reconciliation. |
| No Amazon intake on the rehearsal target | [`aa0e39c`](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49011329412) prevented scheduled and already-queued intake, and refused rehearsal with an enabled seller profile. | Supply an approved file shape for manual import. No seller account was connected. |
| No SmartStock notifications from the rehearsal target | [`8bb8c6d`](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49012397180) left notifications pending without resolving a delivery channel and stopped new operations reminders. | Configure and check alerts separately for the intended deployment. No live notification was sent. |
| No accounting transfers from the rehearsal target | [`baf535e`](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49013584606) stopped automatic delivery and manual retry without clearing pending transfers. | Finance chooses the destination and checks amounts, taxes and references in an approved test environment. No live destination was verified. |

Use the [offline checks below](#check-the-seller-sample-locally) to validate the seller-file shape and opening-stock export before loading anything. Keep the migration rehearsal target isolated. Run Finance transfer acceptance separately, using only the approved test destination, rather than enabling delivery on the rehearsal target.

### Recovering the in-app notification inbox

- [Refresh and access checks](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49720704333): a simulated temporary failure kept the last confirmed alerts for the same company and blocked marking them as read. A simulated permission refusal cleared the alerts and badge even when a parallel feed responded; a later authorized refresh restored the list. No real membership was changed.
- [Mute save and retry](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49724004195): a simulated failed save left the checkbox and order alerts unchanged. A successful ERPNext save then hid the order alerts, and the test restored the fixture user's original preference. The disposable run passed 206 browser checks and restored the backup on a second site.

This verifies in-app behavior with synthetic orders. It does not verify external delivery, change live notification preferences, or replace an operator walkthrough.

### Recovering an interrupted shelf search

- [ERPNext browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49737007858): the first read for shelf B-03 was deliberately interrupted. The UI hid the old shelves and totals, and Retry requested the same search and page from ERPNext. The result showed B-03 only.
- Component checks covered retrying page two with the same warehouse and search, and hiding results without offering Retry after an explicit permission refusal. No inventory writes or role changes were part of the exercise.

The [warehouse mock-browser verification](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50582718281) supplied a blank quantity in the fixture reply. The application hid both quantities and shelves, then restored them only after retrying a valid reply.

The [isolated ERPNext warehouse check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50584264791) interrupted a shelf search, then returned an incomplete quantity. The screen hid stale and incomplete figures until the same read returned valid quantities. A separate case used the lower paging controls with a keyboard; when the requested page disappeared, the app reloaded the surviving page for the same search and focused its heading. All 345 native browser checks and the disposable restore passed.

During operator practice, have the employee search within the assigned warehouse and recover a temporary read failure without starting a new search or relying on quantities from the previous page. Record the observed result in the private [practice record](operator-practice-record.md).

### Direct sales quotes and order handoff

| What to exercise | Verified using synthetic data |
|---|---|
| Configure a negotiated price for a SKU outside the first catalog page | [The browser fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49133542165) reopened the price list, found that SKU and quoted two units at €15.50. Editing the list did not change the saved €31.00 quote. [The ERPNext archive check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49136690911) required explicit removal of an archived entry and preserved the existing quote. |
| Set the expiry at a change of business date | [The expiry checks](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49134363434) used the site date rather than browser UTC. The browser component test kept the draft after a definitive midnight-date rejection and required a new click rather than resubmitting it. |
| Retrieve an older quote and follow its order | [A 101-quote ERPNext fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49135337970) recovered the original by exact reference and used its saved price. [After 101 newer draft orders](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49138983584), the converted quote still linked to the original order and reloading kept the reference filter. |
| Recover a lost save reply | [The browser on ERPNext](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49141085233) reloaded the tab after a committed save with a hidden reply. Retrying returned the original quote without duplication. The server also returned the original price after expiry and rejected changed quantities with the same submission reference. |
| Recover when browser storage is blocked | [In the mock browser suite](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49143094547), no quote was sent if the retry reference could not be saved. When cleanup failed after confirmation, the UI kept the saved status and retried cleanup without another quote submission. |
| Convert the same quote from two tabs | [Both authorized tabs](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49141893020) got the same order and saved price. The fixture recorded one conversion audit entry and no stock movement. |

The sales operator still needs to walk through a representative accepted quote and handoff. Finance needs to verify the customer, tax treatment, currency and invoice in the approved test environment. These checks do not establish operator acceptance, commercial readiness or authority to open customer writes.

### Historical receivables (read-only rehearsal)

The panel is for an explicitly opted-in disposable company and invoice-authorized staff only. The browser tests use synthetic postings in ERPNext. SmartStock reads them; it does not post, allocate or refund payments in this exercise.

| What to exercise | Verified on disposable ERPNext |
|---|---|
| Find a synthetic customer without opening quotes | [Customer name search](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50485916862) returned only the selected company's customer labels and identifiers, not quote or price data. |
| Match the result to the selected company | [Company and cutoff check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50487538317) read the authorized invoice for the selected company over HTTPS. Component tests refuse a financial response whose company differs from the selected one. |
| Reopen the historical snapshot after a payment | [Dated browser read](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50484679908) showed 80 outstanding before the later synthetic receipt of 35, 45 at the later date, and 80 again at the original cutoff. |
| Calculate age using the chosen site date | [Age bands on the dated fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50492708589) showed the same invoice at zero days overdue on its due date and one day overdue on the later cutoff. The run passed 327 browser checks, 370 Frappe tests and second-site restore. |
| Keep the advance separate from the invoice | [Unallocated advance on the native fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50493918774) showed the exact 25 advance on the later date only. The invoice was still 45 outstanding at that date and 80 at the earlier cutoff. All 328 native browser checks, 370 Frappe tests and second-site restore passed. |
| Preserve an independent unused credit | [Unused credit in the native browser](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50495364283) showed credit 20 with its own voucher and original invoice reference, alongside unused advance 25. The invoice remained 45 at the later date; at the earlier cutoff it was still 80 and neither later item appeared. All 329 native browser checks, 370 Frappe tests and second-site restore passed. |
| Stop when an entry needs review | [Unsupported entry on the native fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50496686958) used an independent synthetic journal. SmartStock returned no part of the current snapshot and referred Finance to the ERPNext report. The earlier supported snapshot still showed 80. All 330 native browser checks, 370 Frappe tests and restore passed. |
| Use the due date, not the posting date | [Distinct-date native fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50498039620) posted the invoice before its due date. At the due-day cutoff the invoice stayed current with zero days overdue, using the verified due date rather than its posting date. All 331 native browser checks, 370 Frappe tests and second-site restore passed. |
| Restore the exact receivables evidence | [The second-site restoration](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50502865997) matched the original synthetic invoice and its dated allocations without enabling the preview on the restored site. The invoice retained 45 outstanding after the 35 allocation; the separate advance of 25 and linked credit of 20 stayed distinct. The isolated target had an empty background queue. The same run passed all 371 Frappe tests and 331 real-browser checks. This is not a production recovery drill or Finance sign-off. |

The local checks also cover the 30/31, 60/61 and 90/91 day boundaries and localized guidance when data cannot be verified. In the two-zone component tests, the same UTC instant had different site dates for synthetic Jerusalem and Berlin sites. Switching Arabic, German or English did not overwrite an authoritative or manually selected cutoff. This does not identify the actual pilot site's timezone. Repeat the relevant cases on the exact candidate submitted for acceptance; a passing fixture is not an operator acceptance result. Finance must still match the test customer's voucher and currency to ERPNext and approve the actual procedure separately. See the [Finance rehearsal steps](../release/finance-and-operations-setup.md#check-the-read-only-smartstock-rehearsal-panel). This is not operator sign-off or authority to open live writes.

### Historical supplier payables (read-only rehearsal)

The screen is off by default and only available to invoice-authorized staff on an opted-in disposable fixture. The view does not submit a bill, payment, advance allocation or stock movement.

| What to exercise | Verified on disposable ERPNext |
|---|---|
| Reopen supplier balances after a later payment | [The native Accounts Payable fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50499500535) found 90 and 60 at the earlier cutoff. A later payment of 30 left 60 and 60 at the later cutoff; a separate advance of 15 did not reduce either invoice. The exact earlier values remained reproducible. This proves the native fixture, not a SmartStock supplier-payables screen or approval to pay. |
| Read only the opted-in company's mapped supplier | [Guarded native GET checks](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50506219338) returned the mapped names only and used the same exact authorized cutoff for the balance. No contact information or payment operation appears in the read path. |
| Read the stored bill and verify it does not appear before it was posted | [Native Finance browser and restore](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50508009560) found the screen hidden before fixture opt-in. Once enabled, it showed the EUR 10 synthetic purchase invoice, excluded it before posting, and made no write from the preview page. All 334 native browser checks, 371 Frappe tests and the isolated restore passed. |
| Age an open supplier bill at the chosen cutoff | [Due-date check on the same native workflow](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50512811257) matched the shown age and band to the ERPNext purchase invoice due date without using the browser date. All 335 native browser and 371 Frappe checks passed and the isolated restoration succeeded. Boundaries 30/31, 60/61 and 90/91 are verified by component tests, not by creating those debts in the native browser case. |

[An explicit fixture read for unused supplier credits](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50518095359) matched the independent credit of EUR 20 to its original invoice without changing either open bill or the EUR 15 advance; the earlier cutoff excluded it. The mocked Arabic phone screen shows all three sections without any write. In [the separate native browser check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50519662718), Finance displayed an actual synthetic EUR 2 credit with its exact original EUR 10 bill, which still showed EUR 10 outstanding. Reopening the earlier cutoff excluded the note, and the browser sent no write. All 337 native browser checks, 371 Frappe tests and the general fixture restore passed. [The next isolated restore](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/50521086692) matched the EUR 10 bill and its independent EUR 2 credit, their own native payable references and dates, and the disabled preview across source and destination. It passed all 337 native browser and 371 Frappe checks and ended with an empty target queue. This was disposable data and is not a production recovery drill. These check results do not authorize a real supplier payment, confirm any production configuration or substitute for Finance sign-off. See [the operator exercise](supplier-invoice-reconciliation.md#rehearse-a-historical-supplier-balance-without-posting).

### Supplier deliveries and returns

| What to exercise | Verified on disposable ERPNext fixtures |
|---|---|
| Recover a lost supplier receipt | [Retrying all remaining stock after a lost reply returned the original stock entry](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49064403215). A failed list refresh after a confirmed receipt did not send another write. |
| Receive simultaneous deliveries | [Two submissions with the same reference produced one stock entry](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49067699566). [Two different deliveries could not exceed the quantity still open](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49071070157). |
| Receive one SKU in installments | [A three-unit order received two units, then the final unit after reload](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49072947922). The receipt history held two stock entries. |
| Handle a delivery after the order is complete | [The saved reference reused the original stock entry; a different reference was refused](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49075291563). Stock and receipt history were unchanged by the rejected call. |
| Cancel or return with two tabs open | [A stale Cancel after another tab received two units was refused](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49078003438). The order stayed partial and the two units remained in stock. |
| Review a deliberate supplier return | [The review identified stock quantities and the recorded invoice](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49080360519). Keeping the order sent no write; confirmation posted one return and voided the fixture invoice. |

The fully received order's bill uses the original posted receipt quantities and rates. Changing a catalog rate later does not reprice an earlier delivery. This check does not enable partial billing or approve price amendments for undelivered quantities. A separately opted-in Finance rehearsal can preview explicit units from individual posted receipt lines, even during a partial delivery. The opt-in receipt history exposes exact selectable line references only to staff authorized for invoices. The preview shows a subtotal before taxes and charges and has no posting effect. It does not match or account for bills entered outside SmartStock, does not establish any partial bill as paid, and is not a launch setting.

The [purchasing decision's freight example](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/17#issuecomment-7673419713) is also covered by an offline calculation: 60.00 in freight splits into 36.00 and 24.00 across the 6- and 4-unit lots. The goods total stays 1,040.00; the inventory calculation is 1,100.00. Separate tests cover value weighting, agreed explicit amounts, recoverable-tax exclusion, duplicate charge references and deterministic penny reconciliation. These tests neither create a landed-cost voucher nor reconcile an ERPNext stock or payable ledger. Late costs, price approvals, separate partial bills and ledger reconciliation still need distinct integrated evidence.

On the approved pilot site, the warehouse operator still needs to match an actual delivery and return to the physical shelf count, and Finance needs to confirm the invoice or credit treatment. The synthetic checks do not authorize stock movements or payments.

### Device custody and repair recovery

| What to exercise | Verified using synthetic data |
|---|---|
| Find the right device visit | [Full-serial lookup](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49153720530) found both visits outside the first page; a partial value matched neither. [Exact submission lookup](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49156988146) picked the original visit rather than the newest visit, and an unused reference returned no ID. |
| Recover an interrupted device intake | [The mock browser suite](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49157899983) kept only the reference in the tab. [The ERPNext browser fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49159148818) recovered that exact ID without reposting, even with the first details read interrupted. In the mock, a deliberate retry after no result reused the reference. |
| Recover a part issue without deducting it again | [The ERPNext browser fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49154634282) restored a pending issue and preserved its voucher even when reading history failed. A history-only retry sent no second write, and the shelf quantity fell by exactly one. |
| Keep labor and the service invoice independent of stock | [The labor replay test](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49151735515) retained the original labor entry after the repair was marked ready. [Invoice recovery](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49152619807) kept an acknowledged invoice printable when history failed in the mock browser. The ERPNext server test issued one service invoice without a stock movement. |
| Preview matching observations without claiming removal | [ERPNext browser rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49212672322) showed no candidate until the second check existed. Then it showed the exact paired checks without creating a replacement or changing stock. |
| Document one replacement and recover it after a lost reply | [ERPNext browser rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49214056488) required a matching rescan and explicit attestation. A reload did not resend; the original retry produced one history row and no extra stock movement. All 164 browser checks and an isolated restore passed. |
| Keep storage and history failures from causing duplicate writes | [ERPNext interruption rehearsal](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49215008051) preserved the draft with zero writes when tab storage was blocked. After acknowledgement, reloading history sent no write. All 166 browser checks and an isolated restore passed. |

The development part-issue API can accept one scanned serial for a serial-only part. A new issue requires recorded customer approval, availability of that specific unit on the selected shelf and an exact negative ERPNext ledger match. A mismatch is rolled back. An identical retry returns the original issue, not a second movement. This does not establish physical installation, authorize batch/multi-unit scans, or change the untracked-parts workflow. A separate development API records an operator's installation attestation on a repair in progress. It requires the same part serial on that visit's submitted issue and an opaque evidence reference. The attestation posts no stock or invoice; a later issue cancellation remains visible alongside it. It does not identify which original part was removed or certify the device's current configuration. A separate physical slot check records only the slots and part serials the technician observed for the exact verified device. The newest check replaces the displayed observation, not the historical evidence; omitted slots are unknown, not removed. Observed serials do not prove native stock pedigree, and the observations are valid as of their recorded time only. A replacement record additionally requires an explicit technician attestation, the removed serial in a named slot on the immediately preceding check, and the exact issued and attested installed serial in that same slot on the immediately following check. It never posts stock, makes an accounting entry, or modifies either observation.

Use the [serialized replacement rehearsal](runbook.md#serialized-repair-replacement-rehearsal) to collect the actual technician's evidence on the candidate before considering live work.

[Inventory trace recovery on disposable ERPNext](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49741301167) separated a temporary interruption from a simulated permission refusal. After the temporary interruption, the last confirmed movement page remained and Retry reused its exact movement boundary. After the refusal, previous movements, original assembly and service visits disappeared; a new explicit lookup requested page one again and restored only the currently allowed result. The test did not change a real account's permissions or post inventory as part of the lookup.

Before a real pilot, the operator must match each device, serial and repair ID to a physical custody record, reconcile any replacement part to its shelf voucher, and confirm handover. Finance must review the service item and test invoice separately. Neither sign-off is recorded here.

### Repair consent release gate

**Not accepted for replacements or service charges.** The owner's [scope decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/19#issuecomment-7673563247) separates documented authorization for non-destructive diagnosis from approval to replace parts or charge. An identical free warranty replacement still needs explicit advance approval. A higher charge needs renewed approval before work or billing exceeds the estimate. Do not collect device contents or sensitive customer evidence in the repository.

On any diagnosis-only candidate, verify the server-side setting before operator access, then show that intake, diagnostic notes and handover work while new part issues and service invoices leave no corresponding ERPNext voucher. Existing stock and invoice history must remain readable. Before enabling replacements or service charges, verify on the exact candidate that an approved replacement and fee post at most once, an unapproved replacement or fee creates no voucher, and an estimate cannot be exceeded without a new approval. Record the approval scope and amount separately from the technical fixture result and operator and Finance sign-off.

The isolated approval rules check the exact company, customer and visit; the approved product and cumulative quantity; and the gross invoice amount in the approved currency. A zero-price approval can cover a replacement, not a charge. The development API can append an approval with its time, channel and opaque evidence reference. Re-entering the identical approval for the same visit recovers its original ID; a changed approval needs a later customer approval time. A valid renewal leaves the original record intact. Recording it does not post to stock or accounting. The experimental `require_approval` profile checks cumulative part issues and the ERPNext gross invoice amount against the latest unambiguous approval. It is not the release setting. Keep diagnosis-only mode in place until the approved billing limit, posting and operator checks pass end to end.

- [Replacement quantity checks](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49168551265) rejected an unapproved issue and a second issue over the allowance. Renewing the approval allowed one more part. Replaying the first issue returned its original voucher.
- [Gross billing checks](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49169619679) rejected a synthetic charge of 96 against an 85 limit and left no invoice, ledger, inventory or transfer entry. A renewed limit of 96 allowed one invoice; replay returned it.
- [The corrected ERPNext browser fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49174879400) recovered the original warranty approval ID after a lost reply without moving stock or creating an invoice. A separate authorized issue deducted exactly one part, and refreshing history did not post again. All 144 browser checks passed, and second-site restoration also passed. The earlier 143/144 run used an ambiguous stock-history assertion; it is superseded. [The remaining-quantity check](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49176160516) showed zero remaining and disabled a fresh issue after that one part was deducted.

Record these pilot checks on the exact candidate before enabling the corresponding work:

| Check | Evidence the operator or reviewer must record |
|---|---|
| Intake and custody | Match the device and full serial to the customer and repair ID. Verify the scope of the customer's non-destructive diagnostic authorization outside SmartStock. Compare custody at intake and physical handover. This build does not establish that authorization by itself. |
| Supported replacement | Verify the genuine prior approval, authorized SKU, total quantity and currency. Match the actual part and shelf to the ERPNext stock voucher. In the rehearsal, show that a free covered part moves stock once only after approval. An allowance of zero remaining requires a new approved scope before another issue. |
| Supported charge | In the approved Finance test environment, compare the customer-approved gross amount and currency to the invoice and ledger. Show that an over-estimate attempt leaves no draft invoice, ledger or transfer, and that a documented later approval allows one invoice. |
| Interrupted operation | Interrupt an isolated save, retrieve the original reference, and compare stock and billing before and after. Check that a retry of the same action does not create another voucher. Keep the evidence reference, not private customer messages or device contents. |

A reviewer must explicitly record the operator and Finance outcomes. Automated coverage alone does not open replacements or charges to pilot users.

### Finished-device inspection gate

The owner's [device-history decision](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/issues/19#issuecomment-7673563247) requires results and evidence for power-on self-test, hardware detection, memory, storage, temperature, stability and visual inspection. The development checklist validates all seven distinct results. A recorded failure is valid evidence but is not a pass; a missing result or evidence reference is refused. Use reference IDs for test evidence, not pasted logs or customer details.

The development API records a failed test or a separate retest for a staged single-device build and links it to the operator, order, Work Order and posted manufacturing entry. The inspection distinguishes a captured label from a serial on the positive, posted ERPNext manufacturing movement. An untracked build remains unverified even if all checks pass. The experimental completion API accepts one scanned serial for a serial-only single-unit build, checks the posted manufacturing movement, and reserves that same serial for the order rather than an older stocked unit. The order's completion screen asks for one supported serial, and an interrupted submission can be retried with the exact same scan and operation reference after reloading the same tab. It never resends automatically. Saving an inspection does not send a shipment. The opt-in `smartstock_require_assembly_inspection` map (SmartStock company ID to `true`) applies only to a new dispatch for an order with a Work Order. It requires a passing latest inspection and verifies that the exact native manufactured serial is selected and posted. It refuses a passing checklist on an untracked build. This mode remains a candidate for isolated tests, not a production setting. Before sending a built device in a pilot, verify that the exact finished serial, Work Order, technician, time and evidence appear together; that missing or failed checks prevent a new Delivery Note; and that a complete retest can release only the inspected device. Verify separately that ordinary stocked orders retain their current fulfillment flow.

[The scoped ERPNext fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49188876380) passed 152 browser checks, 241 Frappe tests and a restore. It blocked both missing and failed checks without posting the shipment, then delivered the original scanned serial on a single note after a passing retest. The serial trace API also has a read-only original-assembly view: it reads consumed quantities and any recorded identities from the posted manufacturing entry of a verified single unit, not the planned bill of materials. It neither labels untracked parts nor claims to know which parts are currently installed after service. Production cutover and current-component reconciliation still require separate evidence.

## Reports: recover one read without reloading the others

[Development-branch ERPNext run 49691628121](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49691628121) tested commit `ff995cd` on a disposable site. The browser received a one-time failure for selected reports; retries read from ERPNext.

- **Audit history:** A failed audit read left the summary and stock-ageing controls usable. Retrying fetched only audit rows.
- **Operations summary:** A failed summary read left audit rows visible. Retrying used the reporting period returned by the ERPNext site, with no audit or backlog reload.
- **Daily backlog:** Retrying matched the snapshot dates returned by ERPNext (or the explicit empty state) without reloading the summary or audit history.

All 199 browser checks, 344 Frappe tests, the 20 synthetic PDF checks, and the restore to a second disposable site passed. This confirms fixture recovery after an interrupted read; it does not establish production recovery times, customer data accuracy, or operator or Finance acceptance.

[Development-branch ERPNext run 49949572386](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49949572386) added an audit access-refusal case at `c986f69`. After the first page displayed records read from ERPNext, the browser received a synthetic permission denial on the same company's second-page request. SmartStock cleared the prior audit rows, removed the page controls, and showed the access message without offering an audit retry. The already loaded operations summary remained usable. This differs from a temporary interruption, which keeps the last verified audit page and offers a read-only retry.

The run passed 238 of 238 browser checks, 349 Frappe tests, and 20 synthetic PDF checks. Restore to a second disposable site passed. The refusal was simulated; no real role assignments or production data changed.

### Manufacturing plan: use the displayed dates

**Displayed period** is the range covered by the work orders and workstation capacity on screen. Changing a date field doesn't change that label until **Apply period** loads the new results. If the read fails, the previously loaded results keep their original dates. You can apply the new range again without releasing another work order.

[The disposable ERPNext run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49952729181) verified this after a synthetic work-order release and a simulated read interruption. A successful read switched the displayed period, and the test counted one release. All 239 browser checks and the restore passed; this does not establish operator acceptance.

## Dashboard: recover saved layout and waiting orders independently

[Development-branch ERPNext run 49705345478](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49705345478) tested commit `0acd19b` on a disposable site. After a one-time failure, retrying dashboard layout read both saved layouts without saving settings or fetching the summary or stock figures again. Separately, retrying the waiting-order preview issued one read for up to five waiting orders, matched the returned references, and kept the preview open. The separate full Orders screen still uses its normal page size.

All 201 browser checks, 344 Frappe tests, the 20 synthetic PDF checks, and restore to a second disposable site passed. These tests establish recovery behavior on the synthetic fixture, not production performance or operator acceptance.

[The exact-order Dashboard follow-up](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49964450562) opened one waiting order by its internal ID and showed that same record after reloading the page. Use **View all orders** to return to the unfiltered list. The fixture also checked that matching seller references stay separate across accounts and companies. All 242 browser checks and the restore to a second disposable site passed. This is synthetic evidence, not operator acceptance.

[The seller-labelled notification follow-up](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49966681277) opened only the selected order in the same company, without falling back to a broad search. It checked that the displayed seller and market matched the returned order. All 243 browser checks and the second-site restore passed on synthetic data.

## Supervised build return: re-inspect a changed list

On the [disposable ERPNext fixture](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49709299308) for `b7dd5c1`, a supervisor's earlier inspected list became stale after a damaged part was moved to quarantine. Sending the old list revision was rejected before any return movement or change to the shelf and work-in-progress balances. Confirming the new list created one return movement; repeating that confirmation did not create a second one. The quarantined unit did not become available stock.

The current interface attaches the revision of the inspected list. Existing API clients that omit the optional revision retain their earlier behavior and are not covered by the stale-list rejection. The fixture passed 344 Frappe tests, 201 browser checks, 20 synthetic PDFs and the restore to a second disposable site. This does not approve warehouse operating procedures, production writes, or pilot cutover.

**Optional company policy.** [Run 49713357594](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49713357594) on `42fa142` verified that a company with revision enforcement enabled rejects a missing revision without moving parts, and that a current revision returns them once. [Run 49714702965](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49714702965) on `5d868d2` verified that enabling it for a different company does not require a revision for this company's legacy client. Each run passed 344 Frappe tests, 201 browser checks, 20 synthetic PDFs and the second-site restore. The option defaults off. Before asking for rollout approval, inventory every returning client and verify with a supervisor on an isolated site that each client reads the latest list, sends its revision, and handles a refusal without trying to bypass it.

## Earlier fixture evidence on the development branch

| Candidate and evidence | What passed | What it does not establish |
|---|---|---|
| `8181682` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48975422276) | A stock count was posted, the browser lost the reply, and retry after reload returned the same ERPNext Stock Entry. | Physical count accuracy or recovery for a real operator session. |
| `cfc240e` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48977293537) | A partial supplier receipt replay returned its original Stock Entry; a separate delivery of the same quantity produced a different entry. All 66 browser checks passed. | A real supplier delivery or review of warehouse procedures. |
| `cdef17a` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48979949250) | 67 browser checks passed, including receipt history across separate deliveries, and restoration to a second disposable site passed. | Customer backup recovery targets, live accounting reconciliation, or approval to open writes. |
| `ba33b7e` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48982076296) | 67 browser checks passed, including accounting retry and ownership transfer in the selected company. Second-site restoration passed. | Live Finance acceptance or an ownership change outside a disposable fixture. |
| `5efa5de` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48990719041) | All 67 real-browser checks passed, including ownership transfer and hand-back. The disposable-site restore passed. | Recovery targets for a production site, or pilot sign-off. |
| `36d8fb3` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48992810671) | Restore ran and verified stock, memberships, audit, attachments and pending work even though the browser job failed. | A passing browser suite. The assembly fixture and ownership browser checks failed in this run. |
| `5a55e34` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48994087429) | 71 of 71 real-browser checks passed. An imported build-to-order device reserved its default BOM; the printout showed two parts on shelf A-01. Picking and assembly produced one device, and dispatch produced a matching delivery printout. Ownership hand-back and second-site restore also passed. | Real stock reconciliation, an invoice for this build-to-order case, or operator/Finance approval. |
| `87e6ae8` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/48996843130) | 74 of 74 real-browser checks passed. The assembled device invoice matched its delivery note, quantity, selling price and printout; reopening showed the original invoice. The server test confirmed retries created no duplicate invoice or stock movement, and restore passed. | Finance approval of live prices, taxes, accounting transfer or access to open customer writes. |
| `52e9ab1` · [ERPNext smoke run](https://github.com/MahmoudAlmodalal/SmartStock-ERP-/actions/runs/49015463965) | 74 of 74 real-browser checks and restore passed. The preview was read-only, an unknown mode was rejected, and an explicit save wrote one order and one review. | A production seller export, configured account, or approval to migrate. |

Fixture results apply only to the listed commits and synthetic data. If the candidate changes, record the new commit and evidence below. Keep screenshots and test data private if they contain real people or business records.

## Required before scheduling the pilot

| Input | Who provides it | Evidence to record |
|---|---|---|
| Seller order-file shape | Seller or project owner | One header row and a few redacted or synthetic rows matching the real export. Include a ready-made item and a build-to-order item; preserve delimiters, dates and quantity formats. |
| Warehouse setup and opening balances | Warehouse operator | One warehouse, shelf codes, units and precision; an approved opening-stock source and the person who reconciles totals against the physical count. |
| Accounting destination and transfer method | Finance | Program name, test import method, approved rate source and a redacted account/tax mapping. Identify who is allowed to issue invoices and approve reconciliation. |
| Test environment and recovery owner | Operator | Candidate commit and image digest, isolated site, approved backup location, and target recovery time and point. |
| Pilot start and stop authority | Project owner | The operator and Finance reviewers, pilot time window, and the person who can pause the pilot. |

Do not attach credentials, secret keys, unredacted order files, customer addresses or production backups to the repository or GitHub issues.

### Check the seller sample locally

From the repository root, run the same parser used by SmartStock without starting ERPNext:

```sh
python3 -m smartstock.order_file_preflight docs/pilot/seller-order-sample.tsv
python3 -m smartstock.order_file_preflight /path/to/redacted-seller-sample.csv
```

The [checked-in sample](seller-order-sample.tsv) is fictional. The checker prints counts and row errors, not order IDs, SKUs, addresses or filenames. Data rows start at 1 after the header; additional lines inside a quoted field do not affect the row number. It exits 0 when the sample passes the format check and 1 when it needs work. If an item ID repeats within one order, the checker reports both data row numbers; the importer holds that order for review and can still import unrelated orders. Every data row must match the header width, including empty trailing fields. A row with too few or too many columns holds its order for review when the order ID is readable. Extra named columns are allowed, but repeated required headers are not. Broken CSV or TSV quoting rejects the entire file before import, since a broken field can hide subsequent rows. Purchase dates and times must be valid calendar and clock values. The original time zone offset, when supplied, is kept. The check does not verify SKU mappings, account permissions, company settings, duplicates against existing orders or posting.

### Check an opening-stock export locally

Use the same validation rules as the migration rehearsal before loading anything into ERPNext:

```sh
python3 -m smartstock.migration_preflight docs/pilot/opening-stock-sample.json
python3 -m smartstock.migration_preflight /path/to/approved-opening-export.json
```

The [sample](opening-stock-sample.json) is fictional. The checker requires the migration JSON with its company, product and shelf mappings, plus at least one opening balance. The checker and file-based rehearsal both accept UTF-8 with or without a byte-order mark (BOM) and reject repeated JSON keys or non-finite numbers. It checks for duplicate product/shelf balances, invalid quantities or valuation rates, and cross-company references. Opening rows support untracked quantity and value only. The checker rejects unsupported row fields and products explicitly marked for tracking in those rows; ERPNext also checks the mapped Item before writing. If the warehouse uses serial numbers or lot IDs for its opening stock, plan a separate rehearsal that preserves those existing identities. It reads up to 5 MB, makes no network calls and changes nothing. The report shows record counts, grouped error codes, and the first 100 opening-stock errors by one-based position in the `opening_stock` array (not the file's line numbers). Duplicates also show the first record's position. The report omits source IDs, SKU values, emails, prices and file paths. Exit 0 means the file passed these checks; it does not certify physical counts, approve valuation rates, or create Stock Reconciliation entries.

## Run record

| Field | Evidence |
|---|---|
| Candidate commit, image digest and date | Pending |
| Isolated environment and synthetic or expressly approved dataset | Pending |
| Warehouse operator and Finance reviewer | Pending |
| Ready-made order reference and build-to-order reference | Pending |
| Baseline measurements | Pending |
| [Warehouse/Finance operational switch verification](runbook.md#record-the-operational-switch-once), for observed derived savings | Pending |

| Acceptance check | Evidence required for a pass | Result |
|---|---|---|
| Order import and stock | Both approved examples import once. Physical counts match before and after pick, staging and dispatch. Record the order, shelf and delivery-note references. | Pending |
| Assembly | Component quantities match the BOM and finished stock matches the build. Record the work order and any approved variance. | Pending |
| Accounting | One invoice per approved shipment, matching amount, taxes and currency in the chosen test accounting program. Record the invoice, external reference and Finance decision. | Pending |
| Operator workflow | The operator verifies printed pick list, parts list, delivery note and invoice. Log corrections and compare the [baseline measures](runbook.md#baseline-record-before-the-pilot-same-measures-after). | Pending |
| Return or interrupted operation | Show how a return or lost response is reconciled. Prove no second stock entry or invoice was created. Record the decision and follow-up. | Pending |
| Backup and recovery | Restore the approved backup to an isolated target, then verify stock, roles, attachments and queued work. Record the recovery time and what was checked. | Pending |

**Release decision:** pending. A fixture CI pass is not authorization to migrate production data, activate a live connector, merge the development branch, or open customer writes.

## Verify a stored acceptance archive

Enable the host setting `smartstock_acceptance_archive_custody_verification` with
`{"enabled": true}`. Pass the original recorder receipt to the verifier and supply
a loader returning the stored text and manifest. Reuse the same verifier for
repeat checks of that receipt. A different receipt conflicts after the first
successful verification. A failed read can be retried. After an integrity
failure, recover the original archive from trusted storage and verify it again
against the original receipt. Verification never authorises launch. A human
must review the evidence and decide whether to proceed.
