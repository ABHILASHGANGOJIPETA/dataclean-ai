"""Optional, one-way projection of sanitized summaries to Astra DB."""
from uuid import UUID, uuid4

from ..config import Settings
from .astra_backend import AstraStorage
from .backend import Storage, StorageError
from .governance_models import Authority, CloudSummary, SyncStatus, digest
from .ledger import Ledger, LedgerError


def _safe_error(exc):
    code = str(exc)
    if code in {"not_configured", "astra_timeout", "astra_request_failed", "astra_collection_missing",
                "astra_configuration_failed", "astra_invalid_payload", "cloud_conflict", "cloud_readback_mismatch"} or (
        code.startswith("astra_http_") and len(code) == len("astra_http_503") and code[-3:].isascii() and code[-3:].isdigit()
    ):
        return code
    return "cloud_storage_error"


def _retryable(code):
    return code in {"astra_timeout", "astra_request_failed", "astra_http_429"} or code.startswith("astra_http_5")


def sync_configured(ledger: Ledger, run: UUID, settings: Settings, authority: Authority, *,
                    enabled: bool = False, max_attempts: int = 2) -> SyncStatus:
    """Activate the configured Astra projection only at the trusted caller's request."""
    authority.require(ledger.workspace, "sync")
    if not enabled:
        return sync_run(ledger, run, None, authority, max_attempts=max_attempts)
    try:
        backend = AstraStorage(settings)
    except StorageError as exc:
        result = SyncStatus(status="failed", code=_safe_error(exc))
        with ledger.transaction() as db:
            key = str(run)
            previous = ledger.get_record(db, "sync", key)
            if previous is None:
                raise LedgerError("run_not_found") from None
            if previous.status == "synced":
                return previous
            ledger.put_record(db, "sync", key, result, run)
            ledger.append(db, "storage_fallback", run_id=run, code=result.code, count=0)
        return result
    return sync_run(ledger, run, backend, authority, max_attempts=max_attempts)


def sync_run(ledger: Ledger, run: UUID, backend: Storage | None, authority: Authority, *, max_attempts=2) -> SyncStatus:
    authority.require(ledger.workspace, "sync")
    if not 1 <= max_attempts <= 3:
        raise ValueError("invalid_sync_attempt_limit")
    if backend is not None and backend.name != "astra":
        raise LedgerError("cloud_projection_requires_astra")
    key = str(run)
    with ledger.transaction(write=False) as db:
        state = db.execute("SELECT state FROM gov_runs WHERE workspace=? AND id=?",
                           (ledger.workspace, key)).fetchone()
        if state is None or state["state"] not in {"completed", "needs_review", "failed"}:
            raise LedgerError("run_not_ready_for_cloud_projection")
        dataset = ledger.get_record(db, "dataset", key)
        execution = ledger.get_record(db, "execution", key)
        validation = ledger.get_record(db, "validation", key)
        quality = ledger.get_record(db, "quality", key)
        previous = ledger.get_record(db, "sync", key)
        if not (dataset and execution and validation):
            raise LedgerError("run_has_no_execution_summary")
    summary = CloudSummary(
        record_type="sanitized_run", record_id=run, revision=1,
        status=state["state"],
        rows=dataset.rows, columns=dataset.columns, changed_cells=execution.changed_cells,
        overall_before=quality.overall_before if quality else None, overall_after=quality.overall_after if quality else None,
    )
    payload = summary.model_dump(mode="json")
    checksum = digest(payload)
    if previous and previous.status == "synced" and previous.checksum == checksum:
        return previous
    if backend is None:
        result = SyncStatus(status="disabled", code="cloud_disabled", checksum=checksum)
    else:
        result = SyncStatus(status="pending", code="pending", checksum=checksum)
        with ledger.transaction() as db:
            ledger.put_record(db, "sync", key, result, run)
        for attempt in range(1, max_attempts + 1):
            try:
                existing = backend.get(key)
                if existing is not None and existing != payload:
                    raise StorageError("cloud_conflict")
                if existing is None:
                    backend.put(key, payload)
                    if backend.get(key) != payload:
                        raise StorageError("cloud_readback_mismatch")
            except StorageError as exc:
                code = _safe_error(exc)
                result = SyncStatus(status="failed", attempts=attempt, code=code, checksum=checksum)
                if not _retryable(code):
                    break
            else:
                result = SyncStatus(status="synced", attempts=attempt, code="verified", checksum=checksum)
                break
    with ledger.transaction() as db:
        ledger.put_record(db, "sync", key, result, run)
        if result.status != "disabled":
            ledger.append(db, "cloud_synced" if result.status == "synced" else "storage_fallback",
                          run_id=run, code=result.code, count=result.attempts)
    return result


def synthetic_probe(backend, *, allow_create: bool):
    """Verify one synthetic record lifecycle, including precise cleanup."""
    record_id = uuid4()
    key = str(record_id)
    outcome = {"metadata": False, "collection_created": False, "created": False,
               "read_created": False, "updated": False, "read_updated": False, "deleted": False,
               "cleanup_verified": False}
    owned = False
    try:
        names = backend.list_collections()
        outcome["metadata"] = True
        if backend.collection_name not in names:
            if not allow_create:
                raise StorageError("astra_collection_missing")
            backend.create_configured_collection()
            outcome["collection_created"] = True
        if backend.get(key) is not None:
            raise StorageError("cloud_conflict")
        initial = CloudSummary(record_type="synthetic_probe", record_id=record_id, revision=1, status="verified",
                               rows=2, columns=1, changed_cells=0).model_dump(mode="json")
        updated = CloudSummary(record_type="synthetic_probe", record_id=record_id, revision=2, status="verified",
                               rows=2, columns=1, changed_cells=1).model_dump(mode="json")
        owned = True
        backend.put(key, initial)
        outcome["created"] = True
        outcome["read_created"] = backend.get(key) == initial
        if not outcome["read_created"]:
            raise StorageError("cloud_readback_mismatch")
        backend.put(key, updated)
        outcome["updated"] = True
        outcome["read_updated"] = backend.get(key) == updated
        if not outcome["read_updated"]:
            raise StorageError("cloud_readback_mismatch")
    except StorageError as exc:
        outcome["error"] = _safe_error(exc)
    finally:
        if owned:
            try:
                outcome["deleted"] = backend.delete(key) == 1
                outcome["cleanup_verified"] = backend.get(key) is None
            except StorageError as exc:
                outcome["cleanup_error"] = _safe_error(exc)
        outcome["probe_id"] = key
    return outcome
