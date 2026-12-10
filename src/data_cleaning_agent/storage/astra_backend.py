"""Astra DB Data API adapter for a pre-existing collection."""
from collections.abc import Callable
from typing import TypeVar

import httpx
from astrapy import DataAPIClient
from astrapy.exceptions import DataAPIException, DataAPITimeoutException

from ..config import Settings
from .backend import Record, StorageError

T = TypeVar("T")


def _request(call: Callable[[], T]) -> T:
    try:
        return call()
    except (DataAPITimeoutException, httpx.TimeoutException):
        raise StorageError("astra_timeout") from None
    except httpx.HTTPStatusError as exc:
        raise StorageError(f"astra_http_{exc.response.status_code}") from None
    except (DataAPIException, httpx.TransportError):
        raise StorageError("astra_request_failed") from None


class AstraStorage:
    name = "astra"

    def __init__(self, settings: Settings):
        if not settings.astra_endpoint or settings.astra_token is None:
            raise StorageError("not_configured")
        self.timeout_ms = int(settings.timeout_seconds * 1000)
        self.collection_name = settings.astra_collection
        try:
            self.db = DataAPIClient(token=settings.astra_token.get_secret_value()).get_database(
                settings.astra_endpoint, keyspace=settings.astra_keyspace,
            )
            self.collection = self.db.get_collection(self.collection_name)
        except (DataAPIException, ValueError):
            raise StorageError("astra_configuration_failed") from None

    def list_collections(self) -> frozenset[str]:
        """Check keyspace access without creating collections or reading records."""
        return frozenset(_request(lambda: self.db.list_collection_names(timeout_ms=self.timeout_ms)))

    def check(self) -> None:
        if self.collection_name not in self.list_collections():
            raise StorageError("astra_collection_missing")

    def put(self, key: str, record: Record) -> None:
        _request(lambda: self.collection.replace_one(
            {"_id": key}, {"_id": key, "payload": record}, upsert=True, timeout_ms=self.timeout_ms,
        ))

    def get(self, key: str) -> Record | None:
        document = _request(lambda: self.collection.find_one({"_id": key}, timeout_ms=self.timeout_ms))
        if document is None:
            return None
        payload = document.get("payload")
        if not isinstance(payload, dict):
            raise StorageError("astra_invalid_payload")
        return payload

    def create_configured_collection(self) -> None:
        """Use only after the caller authorizes project collection creation."""
        _request(lambda: self.db.create_collection(self.collection_name, collection_admin_timeout_ms=self.timeout_ms))

    def delete(self, key: str) -> int:
        result = _request(lambda: self.collection.delete_one({"_id": key}, timeout_ms=self.timeout_ms))
        return result.deleted_count
