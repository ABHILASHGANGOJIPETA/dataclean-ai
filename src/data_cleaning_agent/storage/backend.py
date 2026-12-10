"""Shared interface for storing JSON records under stable IDs."""
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import JsonValue

Record = dict[str, JsonValue]


class StorageError(Exception):
    """A storage operation failed with a safe, printable category."""


class Storage(Protocol):
    name: str

    def check(self) -> None: ...
    def put(self, key: str, record: Record) -> None: ...
    def get(self, key: str) -> Record | None: ...


@dataclass(frozen=True)
class StorageSelection:
    backend: Storage
    astra_status: str


def select_storage(astra_factory: Callable[[], Storage] | None, sqlite_path: Path) -> StorageSelection:
    """Choose the backend once so later writes cannot silently split history."""
    from .sqlite_backend import SQLiteStorage

    status = "not_configured"
    if astra_factory is not None:
        try:
            astra = astra_factory()
            astra.check()
        except StorageError as exc:
            status = str(exc)
        else:
            return StorageSelection(astra, "ok")
    local = SQLiteStorage(sqlite_path)
    local.check()
    return StorageSelection(local, status)
