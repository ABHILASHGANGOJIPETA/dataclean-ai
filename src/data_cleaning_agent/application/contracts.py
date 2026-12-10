"""Request contracts for the local HTTP application."""
from typing import Literal
from uuid import UUID

from pydantic import Field

from ..cleaning.models import Model
from ..planning.contracts import Recipe
from ..profiling.configuration import ProfilingConfig
from ..storage.governance_models import Digest, Identifier
from ..storage.rule_memory import RuleSpec


class SheetSelection(Model):
    index: int = Field(ge=0, le=2047)


class ProfileRequest(Model):
    config: ProfilingConfig = Field(default_factory=ProfilingConfig)
    references: dict[Identifier, UUID] = Field(default_factory=dict, max_length=12)
    reference_sheets: dict[Identifier, int] = Field(default_factory=dict, max_length=12)


class PlanRequest(Model):
    mode: Literal["auto", "manual", "mock", "live"] = "auto"
    confirm_live: bool = False
    recipes: tuple[Recipe, ...] = Field(default=(), max_length=20)
    include_memory: bool = True
    parent_run_id: UUID | None = None
    iteration_limit: int = Field(default=5, ge=1, le=12)
    affected_record_limit: int = Field(default=500, ge=2, le=5000)


class ReviewRequest(Model):
    revision: Digest
    decision: Literal["approve", "reject"]


class ConfirmRequest(Model):
    revision: Digest
    confirm: Literal[True]


class RuleRequest(Model):
    specification: RuleSpec


class RuleState(Model):
    status: Literal["approved", "deactivated", "revoked"]


class RuleShortcut(Model):
    column: Identifier
    issue: Identifier
    mapping: dict[str, str] = Field(min_length=1, max_length=100)
