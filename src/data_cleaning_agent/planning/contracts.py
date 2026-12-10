"""Structured provider choices and trusted local planning contracts."""
import json
from enum import StrEnum
from typing import Literal

from pydantic import Field, JsonValue

from ..cleaning.models import Model, Preview, Risk


class State(StrEnum):
    OBSERVING = "observing"
    PLANNING = "planning"
    VALIDATING = "validating"
    PREVIEW_READY = "preview_ready"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    EVALUATING = "evaluating"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"
    UNAVAILABLE = "provider_unavailable"


class Limits(Model):
    rounds: int = Field(default=2, ge=1, le=5)
    calls: int = Field(default=4, ge=1, le=10)
    retries: int = Field(default=1, ge=0, le=2)
    operations: int = Field(default=8, ge=1, le=20)
    candidates: int = Field(default=24, ge=1, le=50)
    affected_records: int = Field(default=500, ge=1, le=100000)
    context_bytes: int = Field(default=20000, ge=1000, le=64000)
    response_tokens: int = Field(default=768, ge=128, le=2048)
    execute_seconds: float = Field(default=120, gt=0, le=600)


class Choice(Model):
    candidate: int = Field(strict=True, ge=1, le=50)
    decision: Literal["recommend", "review", "request_context", "defer", "no_action"]
    rationale: Literal["observed_format", "duplicate_evidence", "trusted_context",
                       "uncertain_match", "insufficient_context", "potentially_legitimate", "unsupported"]
    uncertainty: Literal["low", "medium", "high"]


class Choices(Model):
    decisions: tuple[Choice, ...] = Field(max_length=20)


def parse_choices(raw: str) -> Choices:
    """Reject repeated keys and extensions before validating the contract."""
    if len(raw) > 16000:
        raise ValueError("response_size_limit")

    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate_response_key")
        return result

    return Choices.model_validate(json.loads(raw, object_pairs_hook=unique))


class Recipe(Model):
    """Operator-configured parameters. They remain local throughout planning."""
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    issue_id: str
    tool: str
    columns: tuple[str, ...] = ()
    rows: tuple[str, ...] | None = None
    parameters: dict[str, JsonValue] = Field(default_factory=dict, repr=False)
    depends_on: tuple[str, ...] = ()


class Request(Model):
    operation_id: str
    risk: Risk
    approval_required: bool
    preview: Preview
    rationale: str
    expected_impact: str
    alternatives: tuple[str, ...]
    validation: str


class Decision(Model):
    proposal_id: str
    fingerprint: str
    issue_id: str
    category: str
    tool: str | None
    column_ids: tuple[str, ...]
    affected_count: int
    strategy: str
    rationale: str
    uncertainty: str
    alternatives: tuple[str, ...]
    expected_benefit: str
    context_required: str
    validation: str
    policy: str
    provider: str
    model: str
    risk: Risk | None
    approval_required: bool
    execution: str = "pending"
    post_validation: str = "not_assessed"
