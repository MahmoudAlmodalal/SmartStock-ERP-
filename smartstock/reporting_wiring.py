"""SS-15 (#51) reporting wiring: strict row/config parsing over reporting_policy.

Authored fresh for the wiring slice. Site config keys:
- ``smartstock_reporting_roles``: {user_id: role}; unconfigured users are
  denied (fail-closed), unknown roles are denied.
- ``smartstock_reporting_branches``: {user_id: branch} for branch managers.
- ``smartstock_slow_moving_days``: positive int; malformed fails closed.

Previews only: no persistence, rendering, scheduling or export files here.
Every total drills down to source documents via reporting_policy.
"""

from datetime import date

try:
    from smartstock.reporting_policy import (
        AgingItem, ReportDefinition, ReportingError, SourceDocument,
        StockItem, Viewer, aging_report, build_line, cashier_discrepancies,
        drill_down, performance_by, profitability, report_total,
        require_export_access, require_report_access, sales_summary,
        select_documents, slow_moving_value, stock_aging,
    )
except ImportError:  # pragma: no cover - flat layout in some test runners
    from reporting_policy import (  # type: ignore
        AgingItem, ReportDefinition, ReportingError, SourceDocument,
        StockItem, Viewer, aging_report, build_line, cashier_discrepancies,
        drill_down, performance_by, profitability, report_total,
        require_export_access, require_report_access, sales_summary,
        select_documents, slow_moving_value, stock_aging,
    )


def _row(row, allowed, required):
    if not isinstance(row, dict):
        raise ReportingError("invalid_row")
    unknown = set(row) - set(allowed)
    if unknown:
        raise ReportingError("unknown_row_fields")
    for field in required:
        if field not in row or row[field] is None:
            raise ReportingError(f"missing_{field}")
    return row


def _iso_date(value, field):
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        raise ReportingError(f"invalid_{field}")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ReportingError(f"invalid_{field}") from None


def _bool(value, field):
    if type(value) is not bool:
        raise ReportingError(f"invalid_{field}")
    return value


def viewer_from_config(config, user_id):
    """Fail-closed: no configured role -> no viewer, no report."""
    if not isinstance(config, dict) or not isinstance(user_id, str) \
            or not user_id.strip():
        raise ReportingError("reporting_not_configured")
    roles = config.get("smartstock_reporting_roles")
    if not isinstance(roles, dict) or user_id not in roles:
        raise ReportingError("reporting_not_configured")
    branches = config.get("smartstock_reporting_branches")
    branch = branches.get(user_id) if isinstance(branches, dict) else None
    return Viewer(user_id.strip(), roles[user_id], branch)


def slow_moving_days_from_config(config):
    if not isinstance(config, dict) \
            or "smartstock_slow_moving_days" not in config:
        return 90
    value = config["smartstock_slow_moving_days"]
    if type(value) is not int or value < 1:
        raise ReportingError("invalid_slow_moving_days")
    return value


def parse_definition_row(row):
    _row(row,
         ("name", "metric", "currency", "period_start", "period_end",
          "source_doctypes", "include_reversals", "branch", "version"),
         ("name", "metric", "currency", "period_start", "period_end",
          "source_doctypes"))
    sources = row["source_doctypes"]
    if not isinstance(sources, (list, tuple)):
        raise ReportingError("invalid_source_doctypes")
    return ReportDefinition(
        name=row["name"], metric=row["metric"], currency=row["currency"],
        period_start=_iso_date(row["period_start"], "period_start"),
        period_end=_iso_date(row["period_end"], "period_end"),
        source_doctypes=tuple(sources),
        include_reversals=_bool(row.get("include_reversals", False),
                                "include_reversals"),
        branch=row.get("branch"), version=row.get("version", 1))


def parse_document_row(row):
    _row(row,
         ("doctype", "document_id", "amount_cents", "currency", "posted_on",
          "branch", "reversed", "is_reversal"),
         ("doctype", "document_id", "amount_cents", "currency", "posted_on"))
    return SourceDocument(
        doctype=row["doctype"], document_id=row["document_id"],
        amount_cents=row["amount_cents"], currency=row["currency"],
        posted_on=_iso_date(row["posted_on"], "posted_on"),
        branch=row.get("branch"),
        reversed=_bool(row.get("reversed", False), "reversed"),
        is_reversal=_bool(row.get("is_reversal", False), "is_reversal"))


def parse_aging_row(row):
    _row(row, ("document_id", "party", "amount_cents", "due_on"),
         ("document_id", "party", "amount_cents", "due_on"))
    return AgingItem(row["document_id"], row["party"], row["amount_cents"],
                     _iso_date(row["due_on"], "due_on"))


def parse_stock_row(row):
    _row(row, ("sku", "quantity", "unit_cost_cents", "received_on",
               "last_movement_on"),
         ("sku", "quantity", "unit_cost_cents", "received_on",
          "last_movement_on"))
    return StockItem(row["sku"], row["quantity"], row["unit_cost_cents"],
                     _iso_date(row["received_on"], "received_on"),
                     _iso_date(row["last_movement_on"], "last_movement_on"))


def run_report_preview(viewer, definition, document_rows, *, cutoff=None):
    """Access first, then exact selection; total reconciles to sources."""
    require_report_access(viewer, definition)
    docs = [parse_document_row(r) for r in document_rows or ()]
    selected = select_documents(
        definition, docs,
        cutoff=_iso_date(cutoff, "cutoff") if cutoff is not None else None)
    line = build_line(definition.name, selected)
    return {
        "fingerprint": definition.fingerprint,
        "metric": definition.metric,
        "currency": definition.currency,
        "total_cents": report_total((line,)),
        "document_count": len(selected),
        "drill_down": drill_down(line),
    }


def performance_preview(viewer, definition, document_rows, *, group_field):
    require_report_access(viewer, definition)
    if group_field not in ("branch", "doctype"):
        raise ReportingError("invalid_group_field")
    docs = [parse_document_row(r) for r in document_rows or ()]
    selected = select_documents(definition, docs)
    lines = performance_by(
        selected, key=lambda d: getattr(d, group_field) or "unassigned")
    return tuple((line.label, line.amount_cents, drill_down(line))
                 for line in lines)


def aging_preview(viewer, definition, aging_rows, *, as_of):
    require_report_access(viewer, definition)
    report = aging_report([parse_aging_row(r) for r in aging_rows or ()],
                          as_of=_iso_date(as_of, "as_of"))
    return {"as_of": report.as_of.isoformat(), "buckets": report.buckets,
            "total_cents": report.total_cents,
            "overdue_cents": report.overdue_cents}


def stock_aging_preview(viewer, definition, stock_rows, *, as_of, config):
    require_report_access(viewer, definition)
    lines = stock_aging(
        [parse_stock_row(r) for r in stock_rows or ()],
        as_of=_iso_date(as_of, "as_of"),
        slow_moving_days=slow_moving_days_from_config(config))
    return {"lines": lines, "slow_moving_value_cents": slow_moving_value(lines)}


def sales_summary_preview(viewer, definition, row):
    require_report_access(viewer, definition)
    fields = ("gross_receipts_cents", "refunds_cents", "returns_cents",
              "credits_cents", "collected_cents", "invoiced_cents")
    _row(row, fields, fields)
    return sales_summary(**{f: row[f] for f in fields})


def profitability_preview(viewer, definition, row):
    require_report_access(viewer, definition)
    fields = ("invoiced_cents", "returns_cents", "credits_cents",
              "cogs_cents", "freight_cents", "freight_capitalised_in_cogs",
              "bundle_component_cost_cents", "bundle_components_in_cogs",
              "costs_complete")
    _row(row, fields, ("invoiced_cents", "cogs_cents"))
    kwargs = {}
    for field in fields:
        if field in row:
            kwargs[field] = _bool(row[field], field) if field.endswith(
                ("_in_cogs", "_complete")) else row[field]
    return profitability(**kwargs)


def cashier_discrepancy_preview(viewer, definition, shift_rows):
    require_report_access(viewer, definition)
    rows = []
    for row in shift_rows or ():
        _row(row, ("cashier", "expected_cents", "counted_cents"),
             ("cashier", "expected_cents", "counted_cents"))
        rows.append(dict(row))
    return cashier_discrepancies(rows)


def export_preview(viewer, definition, format, document_rows):
    """Permission + shape only; rendering/scheduling remain unbuilt."""
    require_export_access(viewer, definition, format)
    preview = run_report_preview(viewer, definition, document_rows)
    return {"format": format, "fingerprint": preview["fingerprint"],
            "total_cents": preview["total_cents"],
            "row_count": preview["document_count"]}
