"""Typed plans, review artifacts and masked execution reports."""
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

Scalar = str | int | float | bool | None
Column = str


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True, allow_inf_nan=False)


class Risk(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Operation(Model):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    tool: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    issue_ids: tuple[str, ...] = Field(min_length=1, max_length=32)
    columns: tuple[Column, ...] = Field(default=(), max_length=256)
    rows: tuple[str, ...] | None = None
    depends_on: tuple[str, ...] = ()
    reason: str = Field(min_length=1, max_length=512, repr=False)
    parameters: dict[str, JsonValue] = Field(default_factory=dict, repr=False)

    @model_validator(mode="after")
    def unique_scope(self):
        for items in (self.columns, self.rows or (), self.depends_on, self.issue_ids):
            if len(items) != len(set(items)):
                raise ValueError("Operation scope and dependencies must be unique.")
        if self.rows == ():
            raise ValueError("Use explicit row IDs or omit the row selector.")
        return self


class Plan(Model):
    execution_id: UUID = Field(default_factory=uuid4)
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    failure_policy: Literal["stop", "continue"] = "stop"
    operations: tuple[Operation, ...] = Field(min_length=1, max_length=100)

    def ordered(self) -> tuple[Operation, ...]:
        pending = {operation.id: operation for operation in self.operations}
        if len(pending) != len(self.operations) or any(
            dependency not in pending for op in self.operations for dependency in op.depends_on
        ):
            raise ValueError("Duplicate operation IDs or unknown dependencies.")
        ordered = []
        completed = set()
        while pending:
            ready = [op for op in pending.values() if completed.issuperset(op.depends_on)]
            if not ready:
                raise ValueError("Cyclic operation dependencies.")
            for op in ready:
                ordered.append(pending.pop(op.id))
                completed.add(op.id)
        return tuple(ordered)


class Approval(Model):
    operation_id: str
    token: str = Field(pattern=r"^[a-f0-9]{64}$")
    allow_sensitive_or_identifier_imputation: bool = False


class RiskPolicy(Model):
    approve_low: bool = False
    escalate_tools: frozenset[str] = frozenset()


class ValidationResult(Model):
    passed: bool
    code: str


class ChangeRecord(Model):
    operation_id: str
    tool: str
    issue_ids: tuple[str, ...]
    row_id: str | None = None
    column_id: str | None = None
    kind: str
    before: str = "[masked]"
    after: str = "[masked]"
    reason: str = "[masked]"
    parameter_names: tuple[str, ...] = ()
    approved: bool
    executed_at: datetime
    validation: ValidationResult
    retained_row_id: str | None = None


class Preview(Model):
    operation_id: str
    tool: str
    risk: Risk | None = None
    approval_required: bool = False
    token: str | None = None
    changed_cells: int = 0
    affected_rows: int = 0
    removed_rows: int = 0
    removed_columns: int = 0
    conflicts: int = 0
    flags: tuple[str, ...] = ()
    evidence: tuple[dict[str, str | None], ...] = ()
    validation: ValidationResult


class OperationResult(Model):
    preview: Preview
    status: Literal["success", "failure", "skipped", "approval_required"]
    code: str


class RollbackMetadata(Model):
    run_id: str
    original_revision: str
    resulting_revision: str
    available: bool


class ExecutionResult(Model):
    operations: tuple[OperationResult, ...]
    changes: tuple[ChangeRecord, ...]
    rollback: RollbackMetadata
