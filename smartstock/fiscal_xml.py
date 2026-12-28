"""Rehearsal-only EUR XML preflight and original-byte retention.

Checks a narrow UBL / CII header and totals subset. No schema validation,
PDF/A packaging, supplier authentication, issuance or external submission.
"""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import asdict
from decimal import Decimal
from xml.etree import ElementTree as ET

from smartstock.fiscal_policy import (
    EInvoice,
    EInvoiceValidation,
    FiscalError,
    payload_fingerprint,
    validate_einvoice,
)

NS = {
    "b": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2",
    "a": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
    "r": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
    "m": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
}
UBL = "{urn:oasis:names:specification:ubl:schema:xsd:Invoice-2}Invoice"
XRECHNUNG = "urn:cen.eu:en16931:2017#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"


def _text(root, path, *, currency=False):
    nodes = root.findall(path, NS)
    if len(nodes) != 1 or len(nodes[0]) or not (nodes[0].text or "").strip():
        raise FiscalError("invalid_invoice_field")
    if (currency or "currencyID" in nodes[0].attrib) and nodes[0].get("currencyID") != "EUR":
        raise FiscalError("invalid_currency")
    return nodes[0].text.strip()


def _money(text):
    if not re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,2})?", text):
        raise FiscalError("invalid_amount")
    return int(Decimal(text) * 100)


def _ubl(root):
    if _text(root, "b:CustomizationID") != XRECHNUNG:
        raise FiscalError("unsupported_profile")
    if _text(root, "b:DocumentCurrencyCode") != "EUR":
        raise FiscalError("invalid_currency")
    totals = "a:LegalMonetaryTotal/b:"
    party = "/a:Party/a:PartyTaxScheme/b:CompanyID"
    gross = _money(_text(root, totals + "TaxInclusiveAmount", currency=True))
    if _money(_text(root, totals + "PayableAmount", currency=True)) != gross:
        raise FiscalError("unsupported_payable_difference")
    return {
        "format": "xrechnung",
        "invoice_number": _text(root, "b:ID"),
        "seller_tax_id": _text(root, "a:AccountingSupplierParty" + party),
        "buyer_tax_id": _text(root, "a:AccountingCustomerParty" + party),
        "net_cents": _money(_text(root, totals + "TaxExclusiveAmount", currency=True)),
        "tax_cents": _money(_text(root, "a:TaxTotal/b:TaxAmount", currency=True)),
        "total_cents": gross,
    }


def _cii(root):
    profile = "r:ExchangedDocumentContext/m:GuidelineSpecifiedDocumentContextParameter/m:ID"
    if _text(root, profile) != "urn:cen.eu:en16931:2017":
        raise FiscalError("unsupported_profile")
    agreement = "r:SupplyChainTradeTransaction/m:ApplicableHeaderTradeAgreement/m:"
    party = "TradeParty/m:SpecifiedTaxRegistration/m:ID"
    settlement = "r:SupplyChainTradeTransaction/m:ApplicableHeaderTradeSettlement/m:"
    if _text(root, settlement + "InvoiceCurrencyCode") != "EUR":
        raise FiscalError("invalid_currency")
    totals = settlement + "SpecifiedTradeSettlementHeaderMonetarySummation/m:"
    gross = _money(_text(root, totals + "GrandTotalAmount"))
    if _money(_text(root, totals + "DuePayableAmount")) != gross:
        raise FiscalError("unsupported_payable_difference")
    return {
        "format": "zugferd",
        "zugferd_profile": "en16931",
        "invoice_number": _text(root, "r:ExchangedDocument/m:ID"),
        "seller_tax_id": _text(root, agreement + "Seller" + party),
        "buyer_tax_id": _text(root, agreement + "Buyer" + party),
        "net_cents": _money(_text(root, totals + "TaxBasisTotalAmount")),
        "tax_cents": _money(_text(root, totals + "TaxTotalAmount", currency=True)),
        "total_cents": gross,
    }


def _parse(payload):
    if not isinstance(payload, bytes) or not 0 < len(payload) <= 2_000_000:
        raise FiscalError("invalid_payload")
    try:
        data = payload.decode("utf-8-sig")
        if "<!DOCTYPE" in data or "\x00" in data:
            raise FiscalError("unsafe_xml")
        root = ET.fromstring(data)
    except (ET.ParseError, UnicodeError) as error:
        raise FiscalError("invalid_xml") from error
    if root.tag == UBL:
        return _ubl(root)
    if root.tag == f"{{{NS['r']}}}CrossIndustryInvoice":
        return _cii(root)
    raise FiscalError("unsupported_invoice")


class InvoiceArchive:
    """Single-company synthetic test store. The path must be operator-controlled."""

    def __init__(self, path, *, company_tax_id):
        self.path = path
        self.company = company_tax_id
        with self._open() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS documents (
                company TEXT, direction TEXT, digest TEXT, payload BLOB NOT NULL,
                report TEXT NOT NULL, PRIMARY KEY(company,direction,digest))""")

    @contextmanager
    def _open(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.row_factory = sqlite3.Row
            yield db

    def inspect(self, payload, *, direction):
        parsed = _parse(payload)
        digest = payload_fingerprint(payload)
        invoice = EInvoice(**parsed, direction=direction, original_payload_hash=digest)
        party = invoice.buyer_tax_id if direction == "incoming" else invoice.seller_tax_id
        if self.company != party:
            raise FiscalError("party_mismatch")
        report = validate_einvoice(invoice, validation_ref=f"LOCAL-XML-{digest}")
        with self._open() as db:
            db.execute(
                "INSERT OR IGNORE INTO documents VALUES (?,?,?,?,?)",
                (self.company, direction, digest, payload, json.dumps(asdict(report))),
            )
        return self.read(digest, direction)[1]

    def read(self, digest, direction):
        with self._open() as db:
            row = db.execute(
                "SELECT * FROM documents WHERE company=? AND direction=? AND digest=?",
                (self.company, direction, digest),
            ).fetchone()
        if not row:
            raise FiscalError("archive_not_found")
        if payload_fingerprint(row["payload"]) != digest:
            raise FiscalError("archive_payload_changed")
        report = json.loads(row["report"])
        return row["payload"], EInvoiceValidation(
            EInvoice(**report["invoice"]), report["valid"], tuple(report["errors"])
        )
