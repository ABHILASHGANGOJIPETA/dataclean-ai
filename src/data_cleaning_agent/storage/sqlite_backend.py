"""Local JSON record storage using Python's built-in SQLite."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from .backend import Record, StorageError


class SQLiteStorage:
    name = "sqlite"

    def __init__(self, path: Path):
        self.path = path

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=3)

    def check(self) -> None:
        try:
            with closing(self._connect()) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
        except (sqlite3.Error, OSError):
            raise StorageError("sqlite_unavailable") from None

    def put(self, key: str, record: Record) -> None:
        payload = json.dumps(record, allow_nan=False)
        try:
            with closing(self._connect()) as db, db:
                db.execute(
                    "INSERT INTO records VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET payload = excluded.payload",
                    (key, payload),
                )
        except sqlite3.Error:
            raise StorageError("sqlite_write_failed") from None

    def get(self, key: str) -> Record | None:
        try:
            with closing(self._connect()) as db:
                row = db.execute("SELECT payload FROM records WHERE id = ?", (key,)).fetchone()
            return json.loads(row[0]) if row else None
        except (sqlite3.Error, json.JSONDecodeError):
            raise StorageError("sqlite_read_failed") from None
