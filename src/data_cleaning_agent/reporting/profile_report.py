"""Serializable Stage 3 reporting contracts and exclusive JSON export."""
from pathlib import Path

from pydantic import BaseModel, Field, JsonValue

from ..ingestion.loader import SourceMetadata


class Issue(BaseModel):
    issue_id: str
    category: str
    column_id: str | None = None
    affected_row_ids: list[str] = Field(default_factory=list)
    affected_records: int
    evidence: dict[str, JsonValue] = Field(default_factory=dict)
    severity: str
    confidence: float = Field(ge=0, le=1)


class Recommendation(BaseModel):
    issue_id: str
    category: str
    column_id: str | None
    affected_row_ids: list[str]
    affected_records: int
    evidence: dict[str, JsonValue]
    severity: str
    suggested_operation: str
    alternatives: tuple[str, ...]
    rationale: str
    confidence: float
    risk: str
    human_approval_required: bool = True
    required_validation: str


class ColumnProfile(BaseModel):
    column_id: str
    header_preview: str
    inferred_type: str
    type_confidence: float
    semantic_type: str | None = None
    semantic_confidence: float | None = None
    sensitive: bool = False
    missing_count: int
    missing_percent: float
    candidate_missing_count: int
    distinct_count: int
    type_counts: dict[str, int]
    top_frequencies: list[int]
    statistics: dict[str, float] = Field(default_factory=dict)


class QualityDimension(BaseModel):
    assessed: int
    violations: int
    score: float | None
    weight: float
    basis: str


class ProfileReport(BaseModel):
    metadata: SourceMetadata
    columns: list[ColumnProfile]
    row_missing_percent: dict[str, float]
    missing_patterns: list[dict[str, JsonValue]]
    issues: list[Issue]
    recommendations: list[Recommendation]
    severity_distribution: dict[str, int]
    quality: dict[str, QualityDimension]
    overall_score: float | None
    correlation: dict[str, dict[str, float]] = Field(default_factory=dict)
    fuzzy_comparisons: int
    profiling_seconds: float
    warnings: list[str]

    def export_json(self, path: Path) -> None:
        """Use a new JSON file so export cannot overwrite an original dataset."""
        if path.suffix.lower() != ".json":
            raise ValueError("A profiling report must use a .json extension.")
        with path.open("x", encoding="utf-8") as stream:
            stream.write(self.model_dump_json(indent=2))
