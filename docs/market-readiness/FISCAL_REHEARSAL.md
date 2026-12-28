# SS-14 local fiscal rehearsal

Use synthetic data in a private temporary directory per tenant. The adapter has no live credentials, HTTP endpoint or connection to ERPNext. The operator supplies a company, register and actor for the exercise. These values carry no authenticated authority. Run the scenarios from the repository root with `python3 -m pytest -q tests_unit/test_fiscal_*.py`.

## Lost acknowledgement and reconciliation

The following standalone example exercises a simulated interruption, recovery and partial return. Keep the register journal and provider database in separate files. Reopen both files after a restart. Changing the provider identity blocks recovery because an empty replacement cannot establish whether a sale succeeded.

```python
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from smartstock.fiscal_policy import TaxLine
from smartstock.fiscal_rehearsal import FiscalRehearsal, LocalTSE

with TemporaryDirectory() as directory:
    root = Path(directory)

    def client(**conditions):
        return FiscalRehearsal(
            root / "register.db", LocalTSE(root / "provider.db", **conditions),
            company="SYNTHETIC", register="Till-1", actor="Operator-1",
        )

    first = client(lose_ack=True)
    lines = (TaxLine(1900, 10000, 1900), TaxLine(700, 10000, 700))
    first.start("S1", lines)
    assert first.finish("S1").status == "uncertain"
    assert client(offline=True).recover("S1").status == "quarantined"
    register = client()
    assert register.recover("S1").status == "completed"
    register.refund("R1", "S1", lines[:1])
    assert register.finish("R1").status == "returned"
    export = register.export("X1", period_start=date(2020, 1, 1),
                             period_end=date(2100, 1, 1),
                             erp_totals={"S1": 22600, "R1": -11900})
    assert export.verify(register.archived_export("X1"))
    assert export.manifest.total_cents == 10700
```

An unresolved original must be looked up before resending. Only confirmed absence permits another attempt with the same reference. Use `cancel(new_ref, original_ref)` followed by `finish(new_ref)` to reverse an entire completed sale. Returns reserve whole original tax lines, including while an acknowledgement is unresolved.

The export compares the entire register against provider records, then compares each selected reference with independently supplied signed EUR cents for the inclusive Europe/Berlin start dates. It retains internal JSON for DSFinV-K preparation. Real DSFinV-K files, certified signing, first-event timing, terminal and shift reconciliation, ERPNext source extraction and commercial approval remain open.

## Structured invoice headers

Call `InvoiceArchive(private_path, company_tax_id=synthetic_id).inspect(xml_bytes, direction="incoming")` in `smartstock.fiscal_xml`. For outgoing preflight use `direction="outgoing"`. The narrow subset covers UBL XRechnung 3.0 and the EN 16931 CII XML component of a ZUGFeRD rehearsal. Use EUR, UTF-8, one seller and buyer tax ID each, and payable equal to gross. The limit is 2 MB.

The local archive stores exact bytes and arithmetic validation results for parsed, party-matched documents. Retrieve them with `read(report.invoice.original_payload_hash, direction)`. Malformed, unsupported and wrong-party inputs fail before storage. A positive result covers only these local checks. Full schema and business-rule validation, hybrid PDF/A packaging, authenticated counterparties, correction handling, delivery and native invoice issuance require separate integration and acceptance.
