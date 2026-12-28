"""Offline SS-14 rehearsal with separate register and synthetic provider stores.

Never touches ERPNext or a paid service. Use a private disposable directory
per synthetic tenant. The SQLite stores deliberately commit separately so
process loss after provider acceptance can be rehearsed.
"""

import json
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from typing import Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

from smartstock.fiscal_policy import (
    FiscalError,
    FiscalTransaction,
    QualificationGate,
    RegisterExport,
    TaxLine,
    complete_fiscal,
    mark_interrupted,
    payload_fingerprint,
    prepare_register_export,
    recover_fiscal,
    start_fiscal,
    verify_export_file,
)


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _load(payload):
    fields = json.loads(payload)
    fields["tax_lines"] = tuple(TaxLine(**line) for line in fields["tax_lines"])
    return FiscalTransaction(**fields)


def _now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _store(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.row_factory = sqlite3.Row
        yield db


class TestProvider(Protocol):
    """Test-only completion by persistent key and readback after interruption."""

    identity: str

    def finish(self, scope: str, sale: FiscalTransaction) -> FiscalTransaction: ...

    def lookup(self, scope: str, ref: str) -> FiscalTransaction | None: ...

    def records(self, scope: str) -> dict[str, FiscalTransaction]: ...


@dataclass(frozen=True)
class RehearsalExport:
    """Internal DSFinV-K preparation data, never a filing artifact."""

    manifest: RegisterExport
    payload: bytes

    def verify(self, payload):
        return verify_export_file(self.manifest, actual_file_hash=payload_fingerprint(payload))


class LocalTSE:
    """Simulates provider acknowledgement. The references are not signatures."""

    def __init__(self, path, *, lose_ack=False, offline=False):
        self.path = path
        self.lose_ack = lose_ack
        self.offline = offline
        with _store(path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS provider (id INTEGER PRIMARY KEY, identity TEXT)")
            db.execute("INSERT OR IGNORE INTO provider VALUES (1,?)", (str(uuid4()),))
            self.identity = db.execute("SELECT identity FROM provider WHERE id=1").fetchone()[0]
            db.execute("""CREATE TABLE IF NOT EXISTS evidence (
                scope TEXT, ref TEXT, request TEXT NOT NULL, response TEXT NOT NULL,
                issued_at TEXT NOT NULL, PRIMARY KEY(scope,ref))""")

    @contextmanager
    def _connect(self):
        if self.offline:
            raise ConnectionError
        with _store(self.path) as db:
            row = db.execute("SELECT identity FROM provider WHERE id=1").fetchone()
            if not row or row[0] != self.identity:
                raise FiscalError("provider_changed")
            yield db

    def lookup(self, scope, ref):
        with self._connect() as db:
            row = db.execute(
                "SELECT response FROM evidence WHERE scope=? AND ref=?", (scope, ref)
            ).fetchone()
            return _load(row["response"]) if row else None

    def records(self, scope):
        with self._connect() as db:
            rows = db.execute("SELECT ref,response FROM evidence WHERE scope=?", (scope,))
            return {row["ref"]: _load(row["response"]) for row in rows}

    def finish(self, scope, sale):
        if sale.mode != "test" or sale.status != "pending":
            raise FiscalError("test_only")
        with self._connect() as db:
            key = (scope, sale.business_ref)
            existing = db.execute("SELECT * FROM evidence WHERE scope=? AND ref=?", key).fetchone()
            if existing:
                if _load(existing["request"]) != sale:
                    raise FiscalError("provider_conflict")
                return _load(existing["response"])
            done = complete_fiscal(
                sale, provider_ref=f"LOCAL-{uuid4()}", evidence_ref=f"SYNTHETIC-{uuid4()}"
            )
            db.execute(
                "INSERT INTO evidence VALUES (?,?,?,?,?)",
                (*key, _json(asdict(sale)), _json(asdict(done)), _now()),
            )
        if self.lose_ack:
            raise TimeoutError
        return done


class FiscalRehearsal:
    def __init__(self, path, provider: TestProvider, *, company, register, actor):
        for value in (company, register, actor):
            if not isinstance(value, str) or not value.strip() or value.strip() != value:
                raise FiscalError("invalid_register_context")
        self.path = path
        self.scope = _json([company, register])
        self.actor = actor
        self.provider = provider
        with _store(path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS bindings (scope TEXT PRIMARY KEY, identity TEXT)")
            db.execute("INSERT OR IGNORE INTO bindings VALUES (?,?)", (self.scope, provider.identity))
            saved = db.execute("SELECT identity FROM bindings WHERE scope=?", (self.scope,)).fetchone()
            if saved[0] != provider.identity:
                raise FiscalError("provider_changed")
            db.execute("""CREATE TABLE IF NOT EXISTS journal (
                scope TEXT, ref TEXT, actor TEXT NOT NULL, request TEXT NOT NULL,
                current TEXT NOT NULL, started_at TEXT NOT NULL, closed_at TEXT,
                PRIMARY KEY(scope,ref))""")
            db.execute("""CREATE TABLE IF NOT EXISTS exports (
                scope TEXT, ref TEXT, payload BLOB NOT NULL, digest TEXT NOT NULL,
                PRIMARY KEY(scope,ref))""")

    def _row(self, db, ref):
        row = db.execute("SELECT * FROM journal WHERE scope=? AND ref=?", (self.scope, ref)).fetchone()
        if not row:
            raise FiscalError("transaction_not_found")
        if row["actor"] != self.actor:
            raise FiscalError("actor_mismatch")
        return row

    def read(self, ref):
        with _store(self.path) as db:
            return _load(self._row(db, ref)["current"])

    def start(self, ref, tax_lines):
        tx = start_fiscal(gate=QualificationGate(), business_ref=ref, kind="sale", tax_lines=tax_lines)
        if ref != tx.business_ref or any(
            line.net_cents <= 0 or line.tax_cents < 0 for line in tx.tax_lines
        ):
            raise FiscalError("invalid_sale")
        with _store(self.path) as db:
            return self._record(db, tx)

    def _record(self, db, tx):
        payload = _json(asdict(tx))
        db.execute(
            "INSERT OR IGNORE INTO journal VALUES (?,?,?,?,?,?,NULL)",
            (self.scope, tx.business_ref, self.actor, payload, payload, _now()),
        )
        row = self._row(db, tx.business_ref)
        if row["request"] != payload:
            raise FiscalError("operation_conflict")
        return _load(row["current"])

    def cancel(self, ref, original_ref):
        return self._reverse(ref, original_ref, "cancellation", None)

    def refund(self, ref, original_ref, tax_lines):
        """Return one or more original sale lines, given as positive amounts."""
        return self._reverse(ref, original_ref, "return", tuple(tax_lines))

    def _reverse(self, ref, original_ref, kind, lines):
        with _store(self.path) as db:
            original = _load(self._row(db, original_ref)["current"])
            if lines is None:
                lines = original.tax_lines
            if not lines or not all(isinstance(line, TaxLine) for line in lines):
                raise FiscalError("invalid_tax_lines")
            opposite = tuple(TaxLine(line.rate_bps, -line.net_cents, -line.tax_cents) for line in lines)
            tx = start_fiscal(
                gate=QualificationGate(),
                business_ref=ref,
                kind=kind,
                tax_lines=opposite,
                original=original,
            )
            if tx.business_ref != ref:
                raise FiscalError("invalid_business_ref")
            # Count all reservations, even if provider acknowledgement is lost.
            result = self._record(db, tx)
            available = Counter(original.tax_lines)
            for row in db.execute("SELECT request FROM journal WHERE scope=?", (self.scope,)):
                prior = _load(row["request"])
                if prior.original_business_ref == original_ref:
                    for line in prior.tax_lines:
                        key = TaxLine(line.rate_bps, -line.net_cents, -line.tax_cents)
                        available[key] -= 1
                        if available[key] < 0:
                            raise FiscalError("reversal_exceeds_original")
            return result

    def _save(self, db, current):
        db.execute(
            "UPDATE journal SET current=?,closed_at=? WHERE scope=? AND ref=?",
            (
                _json(asdict(current)),
                _now() if current.has_evidence else None,
                self.scope,
                current.business_ref,
            ),
        )
        return current

    def finish(self, ref):
        with _store(self.path) as db:
            row = self._row(db, ref)
            pending = _load(row["current"])
            if row["closed_at"]:
                return pending
            if pending.status != "pending":
                raise FiscalError("recovery_required")
            # Commit the uncertain marker BEFORE sending. A process crash now
            # requires lookup even if it happened just before provider contact.
            uncertain = self._save(db, mark_interrupted(pending, lost_acknowledgement=True))
        with _store(self.path) as db:
            current = _load(self._row(db, ref)["current"])
            if current != uncertain:
                return current
            try:
                result = self.provider.finish(self.scope, pending)
            except (TimeoutError, ConnectionError):
                return current
            return self._adopt(db, current, result)

    def _adopt(self, db, current, result):
        recovered = recover_fiscal(
            current,
            provider_state="found",
            provider_ref=result.provider_ref,
            evidence_ref=result.evidence_ref,
        ).transaction
        if recovered != result:
            raise FiscalError("provider_conflict")
        return self._save(db, recovered)

    def recover(self, ref):
        with _store(self.path) as db:
            current = _load(self._row(db, ref)["current"])
            if current.status not in ("uncertain", "quarantined"):
                return current
            uncertain = replace(current, status="uncertain")
            try:
                result = self.provider.lookup(self.scope, ref)
            except (TimeoutError, ConnectionError):
                state = "unknown"
            else:
                if result is not None:
                    return self._adopt(db, uncertain, result)
                state = "not_found"
            return self._save(db, recover_fiscal(uncertain, provider_state=state).transaction)

    def export(self, export_id, *, period_start, period_end, erp_totals):
        """Compare entire register to provider and selected start dates to ERP cents."""
        if type(period_start) is not date or type(period_end) is not date or period_end < period_start:
            raise FiscalError("invalid_export_period")
        with _store(self.path) as db:
            records, transactions = [], []
            provider = self.provider.records(self.scope)
            rows = db.execute(
                "SELECT * FROM journal WHERE scope=? ORDER BY started_at,ref", (self.scope,)
            )
            for row in rows:
                tx = _load(row["current"])
                if not tx.has_evidence:
                    raise FiscalError("unresolved_transaction")
                if provider.pop(tx.business_ref, None) != tx:
                    raise FiscalError("provider_conflict")
                day = datetime.fromisoformat(row["started_at"]).astimezone(ZoneInfo("Europe/Berlin"))
                if period_start <= day.date() <= period_end:
                    transactions.append(tx)
                    records.append(
                        {
                            "actor": row["actor"],
                            "started_at": row["started_at"],
                            "closed_at": row["closed_at"],
                            "transaction": asdict(tx),
                        }
                    )
            if provider:
                raise FiscalError("provider_conflict")
            if (
                not isinstance(erp_totals, dict)
                or any(type(v) is not int for v in erp_totals.values())
                or erp_totals != {t.business_ref: t.total_cents for t in transactions}
            ):
                raise FiscalError("erp_mismatch")
            payload = _json(
                {
                    "artifact": "SYNTHETIC-DSFinV-K-preparation",
                    "currency": "EUR",
                    "register_scope": json.loads(self.scope),
                    "transactions": records,
                    "period_start": period_start.isoformat(),
                    "period_end": period_end.isoformat(),
                    "export_id": export_id,
                    "operator": self.actor,
                }
            ).encode()
            manifest = prepare_register_export(
                export_id=export_id,
                transactions=transactions,
                period_start=period_start,
                period_end=period_end,
                file_hash=payload_fingerprint(payload),
            )
            try:
                db.execute(
                    "INSERT INTO exports VALUES (?,?,?,?)",
                    (self.scope, manifest.export_id, payload, manifest.file_hash),
                )
            except sqlite3.IntegrityError as error:
                raise FiscalError("duplicate_export") from error
            return RehearsalExport(manifest, payload)

    def archived_export(self, export_id):
        with _store(self.path) as db:
            row = db.execute(
                "SELECT * FROM exports WHERE scope=? AND ref=?", (self.scope, export_id)
            ).fetchone()
            if not row:
                raise FiscalError("export_not_found")
            if row["digest"] != payload_fingerprint(row["payload"]):
                raise FiscalError("export_file_changed")
            return row["payload"]
