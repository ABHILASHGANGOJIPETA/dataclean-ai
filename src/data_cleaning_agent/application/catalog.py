"""Local application catalogue and provisioned access identities."""
from contextlib import closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import sqlite3
from uuid import UUID, uuid4

from pydantic import TypeAdapter

from ..storage.governance_models import Authority, Identifier, now

DDL = """
CREATE TABLE IF NOT EXISTS identities (
    key_hash TEXT PRIMARY KEY, subject TEXT NOT NULL, workspace TEXT NOT NULL, role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_datasets (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, owner TEXT NOT NULL, name TEXT NOT NULL,
    suffix TEXT NOT NULL, sheet INTEGER NOT NULL, sheets TEXT NOT NULL, metadata TEXT NOT NULL,
    state TEXT NOT NULL, code TEXT, created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS app_datasets_workspace ON app_datasets(workspace,created);
CREATE TABLE IF NOT EXISTS app_runs (
    id TEXT PRIMARY KEY, workspace TEXT NOT NULL, dataset_id TEXT NOT NULL REFERENCES app_datasets(id),
    owner TEXT NOT NULL, ledger_id TEXT, mode TEXT NOT NULL, state TEXT NOT NULL, code TEXT,
    revision TEXT, created TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS app_runs_workspace ON app_runs(workspace,created);
CREATE TABLE IF NOT EXISTS app_reviews (
    run_id TEXT NOT NULL REFERENCES app_runs(id), operation TEXT NOT NULL, revision TEXT NOT NULL,
    principal TEXT NOT NULL, decision TEXT NOT NULL, at TEXT NOT NULL,
    PRIMARY KEY(run_id,operation)
);
"""
ROLES = {
    "viewer": frozenset(),
    "operator": frozenset({"execute", "restore"}),
    "manager": frozenset({"execute", "restore", "manage_rules", "preferences", "sync"}),
}


class AppError(ValueError):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


class Catalog:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "application.sqlite3"
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with closing(self.connect()) as db:
            db.executescript(DDL)
            for table, fields in (
                ("app_datasets", ("profile_revision", "profile_request")),
                ("app_runs", ("profile_revision", "source_fingerprint", "parent_run_id", "working_profile_revision",
                              "iteration", "iteration_limit")),
            ):
                existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                for field in fields:
                    if field not in existing:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT")
            db.execute("""UPDATE app_runs SET source_fingerprint=(
                SELECT json_extract(metadata,'$.fingerprint') FROM app_datasets WHERE id=app_runs.dataset_id
            ) WHERE source_fingerprint IS NULL""")
            db.execute("CREATE INDEX IF NOT EXISTS app_runs_dataset ON app_runs(workspace,dataset_id,created)")
            db.execute("""CREATE TABLE IF NOT EXISTS app_jobs (
                kind TEXT NOT NULL, id TEXT NOT NULL, progress TEXT NOT NULL, PRIMARY KEY(kind,id)
            )""")
            db.commit()

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def tx(self, *, write=True):
        try:
            with closing(self.connect()) as db, db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        except sqlite3.Error:
            raise AppError(503, "local_catalog_unavailable") from None

    def provision(self, workspace, role):
        workspace = TypeAdapter(Identifier).validate_python(workspace)
        if role not in ROLES:
            raise ValueError("unknown_role")
        token, subject = secrets.token_urlsafe(48), uuid4()
        with self.tx() as db:
            db.execute("INSERT INTO identities VALUES (?,?,?,?)",
                       (sha256(token.encode()).hexdigest(), str(subject), workspace, role))
        return token

    def identity(self, token):
        if not token or len(token) > 128:
            raise AppError(401, "authentication_required")
        with self.tx(write=False) as db:
            row = db.execute("SELECT * FROM identities WHERE key_hash=?",
                             (sha256(token.encode()).hexdigest(),)).fetchone()
        if row is None:
            raise AppError(401, "invalid_access_token")
        return self.authority(row["subject"], row["workspace"], row["role"])

    @staticmethod
    def authority(subject, workspace, role):
        return Authority(subject=UUID(subject), workspace=workspace, permissions=ROLES[role])

    def approver(self, subject, workspace):
        with self.tx(write=False) as db:
            row = db.execute("SELECT role FROM identities WHERE subject=? AND workspace=?",
                             (subject, workspace)).fetchone()
        if row is None:
            raise AppError(403, "approver_access_unavailable")
        return self.authority(subject, workspace, row["role"])

    def dataset(self, workspace, key):
        with self.tx(write=False) as db:
            row = db.execute("SELECT * FROM app_datasets WHERE workspace=? AND id=?", (workspace, str(key))).fetchone()
        if row is None:
            raise AppError(404, "dataset_not_found")
        return self.dataset_row(row)

    @staticmethod
    def dataset_row(row):
        result = dict(row)
        for name in ("metadata", "sheets"):
            result[name] = json.loads(result[name])
        return result

    def datasets(self, workspace):
        with self.tx(write=False) as db:
            rows = db.execute("SELECT * FROM app_datasets WHERE workspace=? ORDER BY created DESC LIMIT 200",
                              (workspace,)).fetchall()
        return [self.dataset_row(row) for row in rows]

    def run(self, workspace, key):
        with self.tx(write=False) as db:
            row = db.execute("SELECT * FROM app_runs WHERE workspace=? AND id=?", (workspace, str(key))).fetchone()
        if row is None:
            raise AppError(404, "run_not_found")
        return dict(row)

    def runs(self, workspace, dataset=None, *, active_revision=None):
        with self.tx(write=False) as db:
            rows = db.execute("""SELECT * FROM app_runs WHERE workspace=?
                AND (? IS NULL OR dataset_id=?)
                AND (? IS NULL OR (profile_revision=? AND mode<>'mock'))
                ORDER BY created DESC LIMIT 200""",
                (workspace, dataset, dataset, active_revision, active_revision)).fetchall()
        return [dict(row) for row in rows]

    def reviews(self, key):
        with self.tx(write=False) as db:
            rows = db.execute("SELECT * FROM app_reviews WHERE run_id=? ORDER BY at", (str(key),)).fetchall()
        return [dict(row) for row in rows]

    def recover(self):
        with self.tx() as db:
            db.execute("UPDATE app_datasets SET state='interrupted',code='restart_interrupted' WHERE state='profiling'")
            db.execute("""UPDATE app_runs SET state='interrupted',code='restart_interrupted'
                       WHERE state IN ('planning','executing','evaluating','preview_ready','awaiting_approval')""")

    def progress(self, kind, key, payload=None):
        if payload is not None:
            with self.tx() as db:
                db.execute("""INSERT INTO app_jobs VALUES (?,?,?)
                    ON CONFLICT(kind,id) DO UPDATE SET progress=excluded.progress""",
                    (kind, str(key), json.dumps(payload)))
            return payload
        with self.tx(write=False) as db:
            row = db.execute("SELECT progress FROM app_jobs WHERE kind=? AND id=?", (kind, str(key))).fetchone()
        return json.loads(row[0]) if row else None


def insert_dataset(db, key, authority, name, suffix, sheet, sheets, metadata):
    db.execute("""INSERT INTO app_datasets
               (id,workspace,owner,name,suffix,sheet,sheets,metadata,state,code,created) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
               (key, authority.workspace, str(authority.subject), name, suffix, sheet, json.dumps(sheets),
                metadata.model_dump_json(), "uploaded", None, now().isoformat()))
