"""SQLite source of truth for runs, replay claims, records and audit history."""
from collections.abc import Iterator
from contextlib import closing, contextmanager
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from .backend import StorageError
from .governance_models import AuditEvent, Identifier, RECORD_MODELS, RunRecord, canonical, digest, now
from .sqlite_backend import SQLiteStorage

DDL = """
CREATE TABLE IF NOT EXISTS gov_runs (
    workspace TEXT NOT NULL, id TEXT NOT NULL, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
    created TEXT NOT NULL, updated TEXT NOT NULL, PRIMARY KEY(workspace,id)
);
CREATE INDEX IF NOT EXISTS gov_runs_dataset ON gov_runs(workspace,fingerprint,created);
CREATE TABLE IF NOT EXISTS gov_records (
    workspace TEXT NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL, run_id TEXT,
    payload TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
    PRIMARY KEY(workspace,kind,id),
    FOREIGN KEY(workspace,run_id) REFERENCES gov_runs(workspace,id)
);
CREATE INDEX IF NOT EXISTS gov_records_run ON gov_records(workspace,run_id,kind,created);
CREATE TABLE IF NOT EXISTS gov_execution_claims (
    workspace TEXT NOT NULL, effect TEXT NOT NULL, run_id TEXT NOT NULL, claimed TEXT NOT NULL,
    PRIMARY KEY(workspace,effect), FOREIGN KEY(workspace,run_id) REFERENCES gov_runs(workspace,id)
);
CREATE INDEX IF NOT EXISTS gov_claims_by_run ON gov_execution_claims(workspace,run_id);
CREATE TABLE IF NOT EXISTS gov_audit (
    workspace TEXT NOT NULL, seq INTEGER NOT NULL, event_key TEXT NOT NULL, run_id TEXT,
    payload TEXT NOT NULL, hash TEXT NOT NULL, PRIMARY KEY(workspace,seq), UNIQUE(workspace,event_key),
    FOREIGN KEY(workspace,run_id) REFERENCES gov_runs(workspace,id)
);
CREATE INDEX IF NOT EXISTS gov_audit_run ON gov_audit(workspace,run_id,seq);
CREATE TABLE IF NOT EXISTS gov_rules (
    workspace TEXT NOT NULL, rule_id TEXT NOT NULL, version INTEGER NOT NULL,
    schema_signature TEXT NOT NULL, state TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(workspace,rule_id,version)
);
CREATE INDEX IF NOT EXISTS gov_rules_lookup ON gov_rules(workspace,schema_signature,state);
"""
IMMUTABLE = {"dataset", "profile", "plan", "approval", "change", "rejected"}


class LedgerError(StorageError):
    """A safe ledger status."""


class Ledger(SQLiteStorage):
    def __init__(self, path: Path, workspace: str):
        super().__init__(path)
        self.workspace = TypeAdapter(Identifier).validate_python(workspace)
        try:
            # New files inherit the workspace ACL on Windows and start owner-only on POSIX.
            descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        except OSError:
            raise LedgerError("sqlite_open_failed") from None
        else:
            os.close(descriptor)
        try:
            with closing(self._connect()) as connection:
                connection.executescript(DDL)
        except sqlite3.Error:
            raise LedgerError("sqlite_schema_setup_failed") from None

    def _connect(self):
        db = super()._connect()
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @contextmanager
    def transaction(self, *, write=True):
        try:
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        except sqlite3.Error:
            raise LedgerError("sqlite_transaction_failed") from None

    def create_run(self, db, dataset):
        identifier = uuid4()
        timestamp = now().isoformat()
        db.execute("INSERT INTO gov_runs VALUES (?,?,?,?,?,?)",
                   (self.workspace, str(identifier), dataset.fingerprint, "registered", timestamp, timestamp))
        self.put_record(db, "dataset", str(identifier), dataset, identifier)
        self.append(db, "dataset_registered", run_id=identifier)
        return identifier

    def transition(self, db, run, state, *, allowed):
        row = db.execute("SELECT state FROM gov_runs WHERE workspace=? AND id=?",
                         (self.workspace, str(run))).fetchone()
        if row is None or row["state"] not in allowed:
            raise LedgerError("invalid_run_transition")
        db.execute("UPDATE gov_runs SET state=?, updated=? WHERE workspace=? AND id=?",
                   (state, now().isoformat(), self.workspace, str(run)))

    def claim(self, db, run, authorization):
        # The durable claim is committed before any Stage 4 operation starts.
        # Earlier versions keyed claims by effect. Preserve those claims by run.
        if db.execute("SELECT 1 FROM gov_execution_claims WHERE workspace=? AND run_id=?",
                      (self.workspace, str(run))).fetchone():
            raise LedgerError("consumed_plan")
        result = db.execute("INSERT OR IGNORE INTO gov_execution_claims VALUES (?,?,?,?)",
                            (self.workspace, authorization, str(run), now().isoformat()))
        if result.rowcount != 1:
            raise LedgerError("consumed_plan")
        self.transition(db, run, "executing", allowed={"preview"})

    def runs(self, fingerprint=None, *, limit=100):
        if not 1 <= limit <= 1000:
            raise ValueError("invalid_history_limit")
        with self.transaction(write=False) as db:
            if fingerprint is None:
                rows = db.execute("SELECT * FROM gov_runs WHERE workspace=? ORDER BY created DESC LIMIT ?",
                                  (self.workspace, limit)).fetchall()
            else:
                rows = db.execute("SELECT * FROM gov_runs WHERE workspace=? AND fingerprint=? ORDER BY created DESC LIMIT ?",
                                  (self.workspace, fingerprint, limit)).fetchall()
        return [RunRecord(run_id=row["id"], dataset_fingerprint=row["fingerprint"],
                          status=row["state"], created_at=row["created"], updated_at=row["updated"],
                          recovery="review_required" if row["state"] == "executing" else "none") for row in rows]

    def put_record(self, db, kind, key, value, run=None):
        model = RECORD_MODELS[kind].model_validate(value.model_dump(mode="python"))
        payload = canonical(model)
        existing = db.execute("SELECT payload,run_id FROM gov_records WHERE workspace=? AND kind=? AND id=?",
                              (self.workspace, kind, key)).fetchone()
        run_id = str(run) if run is not None else None
        if existing:
            if existing["run_id"] != run_id:
                raise LedgerError("record_run_mismatch")
            if existing["payload"] == payload:
                return False
            if kind in IMMUTABLE:
                raise LedgerError("immutable_record_conflict")
            db.execute("UPDATE gov_records SET payload=?,updated=? WHERE workspace=? AND kind=? AND id=?",
                       (payload, now().isoformat(), self.workspace, kind, key))
        else:
            timestamp = now().isoformat()
            db.execute("INSERT INTO gov_records VALUES (?,?,?,?,?,?,?)",
                       (self.workspace, kind, key, run_id, payload, timestamp, timestamp))
        return True

    def get_record(self, db, kind, key):
        row = db.execute("SELECT payload FROM gov_records WHERE workspace=? AND kind=? AND id=?",
                         (self.workspace, kind, key)).fetchone()
        return RECORD_MODELS[kind].model_validate_json(row[0]) if row else None

    def records(self, *, run=None, kind=None, limit=1000):
        if not 1 <= limit <= 10000 or kind is not None and kind not in RECORD_MODELS:
            raise ValueError("invalid_record_query")
        with self.transaction(write=False) as db:
            rows = db.execute(
                """SELECT kind,id,run_id,payload,created,updated FROM gov_records
                   WHERE workspace=? AND (? IS NULL OR run_id=?) AND (? IS NULL OR kind=?)
                   ORDER BY created,id LIMIT ?""",
                (self.workspace, str(run) if run else None, str(run) if run else None, kind, kind, limit),
            ).fetchall()
        return [{"kind": row["kind"], "id": row["id"], "run_id": row["run_id"], "created_at": row["created"],
                 "updated_at": row["updated"],
                 "record": RECORD_MODELS[row["kind"]].model_validate_json(row["payload"]).model_dump(mode="json")}
                for row in rows]

    def append(self, db, event, *, run_id=None, operation_id=None, code=None, count=None, subject=None, key=None):
        key = key or uuid4().hex
        existing = db.execute("SELECT payload FROM gov_audit WHERE workspace=? AND event_key=?",
                              (self.workspace, key)).fetchone()
        if existing:
            item = AuditEvent.model_validate_json(existing["payload"])
            if (item.event, item.run_id, item.operation_id, item.code, item.count, item.subject) != (
                event, run_id, operation_id, code, count, subject
            ):
                raise LedgerError("audit_key_conflict")
            return item
        previous = db.execute("SELECT seq,hash FROM gov_audit WHERE workspace=? ORDER BY seq DESC LIMIT 1",
                              (self.workspace,)).fetchone()
        item = AuditEvent(workspace=self.workspace, sequence=previous["seq"] + 1 if previous else 1,
                          event=event, key=key, run_id=run_id, operation_id=operation_id, code=code, count=count,
                          subject=subject, previous_hash=previous["hash"] if previous else None, event_hash="0" * 64)
        item = item.model_copy(update={"event_hash": digest(item.model_dump(mode="json", exclude={"event_hash"}))})
        db.execute("INSERT INTO gov_audit VALUES (?,?,?,?,?,?)", (self.workspace, item.sequence, key,
                   str(run_id) if run_id else None, canonical(item), item.event_hash))
        return item

    def audit(self, run=None, *, limit=1000):
        if not 1 <= limit <= 10000:
            raise ValueError("invalid_audit_limit")
        with self.transaction(write=False) as db:
            rows = db.execute("SELECT payload FROM gov_audit WHERE workspace=? AND (? IS NULL OR run_id=?) ORDER BY seq LIMIT ?",
                              (self.workspace, str(run) if run else None, str(run) if run else None, limit)).fetchall()
        return [AuditEvent.model_validate_json(row[0]) for row in rows]

    def export_changes(self, run: UUID) -> Iterator[dict]:
        """Stream all validated masked changes for one workspace run."""
        with self.transaction(write=False) as db:
            rows = db.execute(
                "SELECT payload FROM gov_records WHERE workspace=? AND run_id=? AND kind='change' ORDER BY created,id",
                (self.workspace, str(run)),
            )
            for row in rows:
                yield RECORD_MODELS["change"].model_validate_json(row[0]).model_dump(mode="json")

    def export_audit(self, run: UUID) -> Iterator[dict]:
        """Stream the complete validated event history for one workspace run."""
        with self.transaction(write=False) as db:
            rows = db.execute(
                "SELECT payload FROM gov_audit WHERE workspace=? AND run_id=? ORDER BY seq",
                (self.workspace, str(run)),
            )
            for row in rows:
                yield AuditEvent.model_validate_json(row[0]).model_dump(mode="json")

    def verify_audit(self):
        try:
            with self.transaction(write=False) as db:
                rows = db.execute("SELECT seq,event_key,run_id,payload,hash FROM gov_audit WHERE workspace=? ORDER BY seq",
                                  (self.workspace,))
                previous = None
                for expected, row in enumerate(rows, 1):
                    item = AuditEvent.model_validate_json(row["payload"])
                    if (item.workspace != self.workspace or expected != item.sequence or expected != row["seq"]
                        or item.key != row["event_key"] or (str(item.run_id) if item.run_id else None) != row["run_id"]
                        or item.previous_hash != previous or item.event_hash != row["hash"]
                        or item.event_hash != digest(item.model_dump(mode="json", exclude={"event_hash"}))):
                        return False
                    previous = item.event_hash
            return True
        except ValueError:
            return False
