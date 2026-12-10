from unittest.mock import Mock

import httpx
import pytest

from data_cleaning_agent.config import Settings
from data_cleaning_agent.storage import astra_backend
from data_cleaning_agent.storage.backend import StorageError, select_storage
from data_cleaning_agent.storage.sqlite_backend import SQLiteStorage


@pytest.fixture
def astra(monkeypatch):
    sdk = Mock()
    monkeypatch.setattr(astra_backend, "DataAPIClient", sdk)
    settings = Settings(astra_endpoint="https://example.invalid", astra_token="fake")
    adapter = astra_backend.AstraStorage(settings)
    return adapter, sdk.return_value


def test_astra_probe_is_read_only_and_uses_default_keyspace(astra):
    adapter, client = astra
    adapter.db.list_collection_names.return_value = ["unrelated_collection"]
    assert adapter.list_collections() == {"unrelated_collection"}
    client.get_database.assert_called_once_with("https://example.invalid", keyspace="default_keyspace")
    adapter.db.list_collection_names.assert_called_once_with(timeout_ms=12000)
    adapter.db.create_collection.assert_not_called()
    assert adapter.collection.mock_calls == []


def test_astra_record_interface(astra):
    adapter, _ = astra
    adapter.collection.find_one.return_value = {"_id": "example", "payload": {"synthetic": True}}
    adapter.put("example", {"synthetic": True})
    adapter.collection.replace_one.assert_called_once_with(
        {"_id": "example"}, {"_id": "example", "payload": {"synthetic": True}},
        upsert=True, timeout_ms=12000,
    )
    assert adapter.get("example") == {"synthetic": True}


def test_astra_timeout_falls_back_to_sqlite(astra, tmp_path):
    adapter, _ = astra
    adapter.db.list_collection_names.side_effect = httpx.ReadTimeout("sensitive")
    selection = select_storage(lambda: adapter, tmp_path / "probe.sqlite3")
    assert selection.astra_status == "astra_timeout"
    assert selection.backend.name == "sqlite"


def test_storage_uses_astra_when_collection_exists(astra, tmp_path):
    adapter, _ = astra
    adapter.db.list_collection_names.return_value = [adapter.collection_name]
    path = tmp_path / "probe.sqlite3"
    selection = select_storage(lambda: adapter, path)
    assert selection.backend is adapter
    assert selection.astra_status == "ok"
    assert not path.exists()


def test_unconfigured_astra_uses_sqlite(tmp_path):
    selection = select_storage(lambda: astra_backend.AstraStorage(Settings()), tmp_path / "probe.sqlite3")
    assert selection.backend.name == "sqlite"
    assert selection.astra_status == "not_configured"


def test_astra_missing_collection_is_explicit(astra):
    adapter, _ = astra
    adapter.db.list_collection_names.return_value = []
    with pytest.raises(StorageError, match="astra_collection_missing"):
        adapter.check()


def test_sqlite_read_write_and_reopen(tmp_path):
    path = tmp_path / "probe.sqlite3"
    storage = SQLiteStorage(path)
    storage.check()
    assert storage.get("missing") is None
    storage.put("id", {"items": [1, None]})
    assert SQLiteStorage(path).get("id") == {"items": [1, None]}
    storage.put("id", {"value": 2})
    assert SQLiteStorage(path).get("id") == {"value": 2}
