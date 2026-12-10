"""Versioned, typed records at the Stage 6 persistence boundary."""
from datetime import UTC, datetime
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from ..cleaning.models import Model, Risk

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
ColumnID = Annotated[str, Field(pattern=r"^c[1-9][0-9]{0,5}$")]
RowID = Annotated[str, Field(pattern=r"^[a-f0-9]{64}:(csv|[0-9]+):r[0-9]+$")]
Count = Annotated[int, Field(ge=0)]
Score = Annotated[float, Field(ge=0, le=100)]
Dimension = Literal["completeness", "uniqueness", "validity", "consistency", "integrity", "accuracy"]
Permission = Literal["execute", "manage_rules", "sync", "restore", "preferences"]


def now():
    return datetime.now(UTC)


def canonical(model):
    value = model.model_dump(mode="json") if isinstance(model, Model) else model
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(value):
    return sha256(canonical(value).encode()).hexdigest()


class Authority(Model):
    """Identity asserted by the trusted calling application, outside data and model input."""
    subject: UUID
    workspace: Identifier
    permissions: frozenset[Permission]

    def require(self, workspace, permission):
        if self.workspace != workspace or permission not in self.permissions:
            raise PermissionError("trusted_authorization_required")


class Versioned(Model):
    schema_version: Literal[1] = 1


class DatasetRecord(Versioned):
    fingerprint: Digest
    schema_signature: Digest
    rows: Count
    columns: Count
    file_type: Literal["csv", "xlsx"]
    sheet_index: Count | None = None


class ProfileRecord(Versioned):
    categories: dict[Identifier, Count]
    column_categories: dict[ColumnID, dict[Identifier, Count]] = Field(default_factory=dict)
    total: Count
    quality: dict[Dimension, Score | None]
    overall: Score | None


class PlanningRecord(Versioned):
    status: Identifier
    rounds: Count
    requests: Count
    prompt_bytes: Count
    providers: tuple[Literal["manual", "mock", "gemini", "groq", "other"], ...]
    valid_responses: Count


class Explanation(Versioned):
    operation_id: Identifier
    issue_id: Identifier
    category: Identifier
    tool: Identifier | None
    columns: tuple[ColumnID, ...] = ()
    affected_records: Count
    strategy: Literal["recommend", "review", "request_context", "defer", "no_action"]
    rationale_code: Literal["observed_format", "duplicate_evidence", "trusted_context", "uncertain_match",
                            "insufficient_context", "potentially_legitimate", "unsupported", "unknown"]
    uncertainty: Literal["low", "medium", "high"]
    risk: Risk | None = None
    approval_required: bool
    history: tuple[Identifier, ...] = ()
    provider: Literal["manual", "mock", "gemini", "groq", "other"]
    model: Literal["deterministic-local-rules", "scripted-selection", "gemini-3.1-flash-lite", "openai/gpt-oss-20b", "other"]
    policy: Identifier
    execution: Identifier
    validation: Identifier
    origin: Literal["combined", "deterministic"] = "combined"


class PlanRecord(Versioned):
    fingerprint: Digest
    effect_fingerprint: Digest
    dataset_fingerprint: Digest
    revision: Digest
    operations: tuple[Identifier, ...]


class ApprovalRecord(Versioned):
    plan_fingerprint: Digest
    dataset_fingerprint: Digest
    revision: Digest
    operation_id: Identifier
    principal: UUID
    decision: Literal["granted", "rejected"]
    token_digest: Digest
    restricted_imputation_authorized: bool = False
    recorded_at: AwareDatetime = Field(default_factory=now)


class ExecutionRecord(Versioned):
    statuses: dict[Identifier, Literal["success", "failure", "skipped", "approval_required"]]
    changed_cells: Count
    removed_rows: Count
    seconds: float = Field(ge=0)
    resulting_revision: Digest | None = None


class ValidationRecord(Versioned):
    status: Literal["complete", "needs_review", "unavailable"]
    resolved: Count = 0
    remaining: Count = 0
    introduced: Count = 0
    source_preserved: bool | None = None


class MaskedChange(Versioned):
    operation_id: Identifier
    issues: tuple[Identifier, ...]
    row_id: RowID | None = None
    column_id: ColumnID | None = None
    kind: Literal["cell", "header", "row_removed", "column_removed", "column_order", "column_added"]
    before: Literal["[masked]"] = "[masked]"
    after: Literal["[masked]"] = "[masked]"
    retained_row: RowID | None = None
    validation_passed: bool


class QualityRecord(Versioned):
    before: dict[Dimension, Score | None]
    after: dict[Dimension, Score | None]
    overall_before: Score | None
    overall_after: Score | None
    overall_after_all_columns: Score | None = None
    quality_excludes_new_features: bool = False


class RejectedRecord(Versioned):
    plan_fingerprint: Digest
    principal: UUID
    operation_ids: tuple[Identifier, ...]
    reason: Literal["operator_rejected"] = "operator_rejected"


class Preference(Versioned):
    name: Literal["prefer_review", "show_historical_outcomes", "include_advisory_rules"]
    enabled: bool
    principal: UUID


class SnapshotRecord(Versioned):
    snapshot_id: UUID
    revision: Digest
    integrity_hash: Digest
    availability: Literal["session_only", "unavailable_after_restart", "restored", "expired"]
    expires_at: AwareDatetime


class SyncStatus(Versioned):
    status: Literal["disabled", "pending", "synced", "failed"]
    attempts: Count = 0
    code: Identifier
    checksum: Digest | None = None


class CloudSummary(Versioned):
    """Only this allowlisted shape can cross the cloud storage boundary."""
    record_type: Literal["sanitized_run", "synthetic_probe"]
    record_id: UUID
    revision: Annotated[int, Field(ge=1)]
    status: Literal["completed", "needs_review", "failed", "verified"]
    rows: Count
    columns: Count
    changed_cells: Count
    overall_before: Score | None = None
    overall_after: Score | None = None


class RunRecord(Versioned):
    run_id: UUID
    dataset_fingerprint: Digest
    status: Literal["registered", "planning", "preview", "rejected", "executing",
                    "completed", "needs_review", "failed", "rolled_back"]
    created_at: AwareDatetime
    updated_at: AwareDatetime
    recovery: Literal["none", "review_required"] = "none"


EventType = Literal[
    "dataset_registered", "profiling_completed", "planning_started", "proposal_generated",
    "proposal_rejected_by_policy", "preview_generated", "approval_requested", "approval_granted",
    "approval_rejected", "execution_started", "operation_dispatched", "operation_completed", "operation_failed",
    "execution_failed",
    "validation_completed", "rollback_performed", "export_generated", "rule_created", "rule_approved",
    "rule_revoked", "rule_deactivated", "storage_fallback", "cloud_synced",
]


class AuditEvent(Versioned):
    workspace: Identifier
    sequence: Count
    key: Identifier
    event: EventType
    run_id: UUID | None = None
    operation_id: Identifier | None = None
    code: Identifier | None = None
    count: Count | None = None
    subject: UUID | None = None
    at: AwareDatetime = Field(default_factory=now)
    previous_hash: Digest | None = None
    event_hash: Digest


RECORD_MODELS = {
    "dataset": DatasetRecord, "profile": ProfileRecord, "planning": PlanningRecord,
    "explanation": Explanation, "plan": PlanRecord, "approval": ApprovalRecord,
    "execution": ExecutionRecord, "validation": ValidationRecord, "change": MaskedChange,
    "quality": QualityRecord, "rejected": RejectedRecord, "preference": Preference,
    "snapshot": SnapshotRecord, "sync": SyncStatus,
}
