"""The stock download path cannot infer an export grant from report access."""
import base64
import sys
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import pytest

from smartstock import stock_reads, stock_report
from smartstock.access import AccessError
from smartstock.fixture_data import COMPANY_A

ACTOR = "person@example.test"


@pytest.fixture
def scope():
    company = Row(company_id=COMPANY_A, actor=ACTOR, erpnext_company="Company A",
                  membership="member", capabilities=("view_stock", "manage_memberships"))
    site = Mock(conf={"smartstock_export_grant_users": [ACTOR]})
    site.get_cached_value.return_value = "EUR"
    site.utils.now_datetime.return_value = "2026-12-28 10:12:00"
    site.db.sql.return_value = [("North <x>", "A-01", "=1+5", "pcs", 7, 2, 1, "501.75")]
    with patch.object(stock_reads, "require_company_access", return_value=company), patch.object(
        stock_report, "frappe", site
    ):
        yield company, site


@pytest.mark.parametrize("grants", [None, ACTOR, [], ["someone@else.test"]])
def test_grant_and_reporting_role_are_rechecked_before_queries(scope, grants):
    company, site = scope
    assert stock_report.document_export_enabled(company)
    site.conf["smartstock_export_grant_users"] = grants
    assert not stock_report.document_export_enabled(company)
    with pytest.raises(AccessError) as error:
        stock_report.stock_report_document(COMPANY_A, "pdf", "en")
    assert error.value.status == 403
    site.conf["smartstock_export_grant_users"] = [ACTOR]
    company.capabilities = ("view_stock",)
    with pytest.raises(AccessError):
        stock_report.stock_report_document(COMPANY_A, "xlsx", "en")
    site.db.sql.assert_not_called()


def test_pdf_scope_exact_amounts_and_escaped_values(scope):
    company, site = scope
    pdfkit = Mock()
    pdfkit.from_string.return_value = b"%PDF-test"
    with patch.dict(sys.modules, {"pdfkit": pdfkit}):
        report = stock_report.stock_report_document(COMPANY_A, "pdf", "ar")
    assert report["company_id"] == COMPANY_A and report["rows"] == 1
    assert base64.b64decode(report["file_base64"]) == b"%PDF-test"
    assert site.db.sql.call_args.args[1]["membership"] == company.membership
    assert site.db.sql.call_args.args[1]["all_warehouses"] == 0
    html = pdfkit.from_string.call_args.args[0]
    assert 'dir="rtl"' in html and "North &lt;x&gt;" in html
    assert "501.75" in html and "EUR" in html and "Company A" in html
    assert "\u202a4\u202c" in html
    assert "disable-local-file-access" in pdfkit.from_string.call_args.kwargs["options"]


def test_pdf_never_returns_truncated_report(scope):
    _, site = scope
    site.db.sql.return_value *= 1501
    with pytest.raises(AccessError) as too_large:
        stock_report.stock_report_document(COMPANY_A, "pdf", "de")
    assert too_large.value.status == 413


def test_malformed_grant_list_does_not_enable_download(scope):
    company, site = scope
    site.conf["smartstock_export_grant_users"] = [ACTOR, None]
    assert not stock_report.document_export_enabled(company)
    with pytest.raises(AccessError):
        stock_report.stock_report_document(COMPANY_A, "xlsx", "de")
