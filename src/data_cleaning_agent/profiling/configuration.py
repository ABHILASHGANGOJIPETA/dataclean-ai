"""Validated, domain-independent profiling settings."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..validation.rules import Rule, compile_pattern

Dimension = Literal["completeness", "uniqueness", "validity", "consistency", "integrity", "accuracy"]
DIMENSIONS = ("completeness", "uniqueness", "validity", "consistency", "integrity", "accuracy")


class ProfilingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    missing_markers: tuple[str, ...] = ("null", "n/a", "unknown", "none", "?")
    identifiers: tuple[str, ...] = ()
    duplicate_keys: tuple[tuple[str, ...], ...] = Field(default=(), max_length=8)
    outlier_groups: dict[str, tuple[str, ...]] = Field(default_factory=dict, max_length=8)
    entity_columns: tuple[str, ...] = ()
    expected_columns: tuple[str, ...] | None = None
    semantic_overrides: dict[str, Literal["identifier", "email", "phone", "name", "postal_code", "currency",
                                          "numeric", "date", "category"]] = Field(default_factory=dict)
    sensitive_patterns: dict[Literal["government_identifier", "financial_account"], str] = Field(default_factory=dict)
    allowed_categories: dict[str, tuple[str, ...]] = Field(default_factory=dict)
    special_characters: dict[str, str] = Field(default_factory=dict)
    rules: tuple[Rule, ...] = ()
    weights: dict[Dimension, float] = Field(default_factory=lambda: dict.fromkeys(DIMENSIONS, 1.0))
    similarity_threshold: float = Field(default=88, ge=0, le=100)
    category_similarity_threshold: float = Field(default=83, ge=0, le=100)
    fuzzy_budget: int = Field(default=20_000, ge=0, le=200_000)
    fuzzy_bucket_size: int = Field(default=24, ge=2, le=128)
    max_fuzzy_matches: int = Field(default=150, ge=1, le=1000)
    max_category_values: int = Field(default=80, ge=2, le=500)
    rare_threshold: float = Field(default=0.01, gt=0, lt=0.5)
    near_constant_threshold: float = Field(default=0.98, gt=0.5, lt=1)
    iqr_multiplier: float = Field(default=1.5, gt=0, le=20)
    z_threshold: float = Field(default=3, gt=0, le=20)
    correlation: bool = False

    @model_validator(mode="after")
    def validate_options(self):
        if any(not 2 <= len(key) <= 6 or len(set(key)) != len(key) for key in self.duplicate_keys):
            raise ValueError("Each composite key must reference two to six distinct columns.")
        if any(not 1 <= len(key) <= 4 or len(set(key)) != len(key) for key in self.outlier_groups.values()):
            raise ValueError("Each anomaly group must reference one to four distinct columns.")
        if any(not 0 <= weight < float("inf") for weight in self.weights.values()) or not any(self.weights.values()):
            raise ValueError("Quality weights must be finite and nonnegative, with at least one positive weight.")
        for pattern in (*self.sensitive_patterns.values(), *self.special_characters.values()):
            if len(pattern) > 512:
                raise ValueError("Configured patterns must have at most 512 characters.")
            compile_pattern(pattern)
        return self
