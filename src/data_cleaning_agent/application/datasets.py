"""Safe local uploads and paginated projections of Stage 3 data."""
from collections import Counter
from dataclasses import dataclass
import json
from functools import lru_cache
from pathlib import PureWindowsPath
import shutil
from uuid import uuid4

from ..ingestion.loader import IngestionError, discover_sheets, load_dataset
from ..profiling.engine import profile_dataset
from ..profiling.values import missing_kind
from ..reporting.profile_report import ProfileReport
from ..storage.governance_models import digest
from ..storage.rule_memory import schema_signature
from ..cleaning.registry import recommend_tools
from .catalog import AppError, insert_dataset

UPLOAD_LIMIT = 32 * 1024 * 1024
PROFILE_LIMIT = 256 * 1024 * 1024


@dataclass(frozen=True)
class DatasetLimits:
    bytes: int = UPLOAD_LIMIT
    rows: int = 100_000
    columns: int = 256
    count: int | None = None
    cells: int | None = None


def filename(value):
    path = PureWindowsPath(value)
    if path.name != value or any(char in value for char in '\\/:*?"<>|') or any(ord(c) < 32 for c in value):
        raise AppError(400, "unsafe_filename")
    suffix = path.suffix.casefold()
    if suffix not in {".csv", ".xlsx"}:
        raise AppError(415, "unsupported_file_type")
    return suffix


class DatasetStore:
    def __init__(self, catalog, limits: DatasetLimits = DatasetLimits()):
        self.catalog = catalog
        self.limits = limits

    def read_source(self, path, sheet):
        return load_dataset(path, sheet=sheet, max_bytes=self.limits.bytes,
                            max_rows=self.limits.rows, max_columns=self.limits.columns, max_cells=self.limits.cells)

    def allocate(self, suffix):
        key = str(uuid4())
        directory = self.catalog.root / "datasets" / key
        directory.mkdir(parents=True, exist_ok=False)
        return key, directory / ("source" + suffix)

    def source(self, item):
        return self.catalog.root / "datasets" / item["id"] / ("source" + item["suffix"])

    def load(self, item):
        data = self.read_source(self.source(item), item["sheet"])
        from ..ingestion.loader import SourceMetadata

        if data.metadata != SourceMetadata.model_validate(item["metadata"]):
            raise AppError(409, "dataset_source_changed")
        return data

    def register(self, key, path, name, authority, sheet=0):
        if self.limits.count is not None and len(self.catalog.datasets(authority.workspace)) >= self.limits.count:
            raise AppError(429, "demo_dataset_limit")
        sheets = discover_sheets(path, max_bytes=self.limits.bytes) if path.suffix == ".xlsx" else ()
        if sheets and not 0 <= sheet < len(sheets) or not sheets and sheet:
            raise AppError(422, "worksheet_not_found")
        dataset = self.read_source(path, sheet)
        with self.catalog.tx() as db:
            insert_dataset(db, key, authority, name, path.suffix, sheet, sheets, dataset.metadata)
        return self.catalog.dataset(authority.workspace, key)

    @staticmethod
    def discard(path):
        path.unlink(missing_ok=True)
        path.parent.rmdir()

    def select_sheet(self, authority, item, index):
        if item["suffix"] != ".xlsx" or index >= len(item["sheets"]):
            raise AppError(422, "worksheet_not_found")
        if index == item["sheet"]:
            return item
        key, target = self.allocate(item["suffix"])
        try:
            with self.source(item).open("rb") as origin, target.open("xb") as stream:
                shutil.copyfileobj(origin, stream)
            from hashlib import file_digest

            with target.open("rb") as copy:
                if file_digest(copy, "sha256").hexdigest() != item["metadata"]["fingerprint"]:
                    raise AppError(409, "dataset_source_changed")
            return self.register(key, target, item["name"], authority, index)
        except Exception:
            self.discard(target)
            raise

    def preview(self, item, offset, limit, *, source_row: int | None = None):
        dataset = self.load(item)
        start = offset
        total = dataset.metadata.rows
        if source_row is not None:
            start = source_row - 2
            total = int(0 <= start < total)
            limit = 1 if offset < total else 0
        return {
            "offset": offset, "limit": limit, "total": total,
            "columns": [{"id": key, "name": str(header)[:120] if header is not None else ""}
                        for key, header in zip(dataset.column_ids, dataset.headers)],
            "rows": [
                {"id": row, "values": [None if missing_kind(value) else "[masked]" for value in values]}
                for row, values in zip(dataset.row_ids[start:start + limit],
                                       dataset.frame.iloc[start:start + limit].itertuples(index=False, name=None))
            ],
        }

    def artifacts(self, item):
        return self.source(item).parent

    def profile(self, item, config, references, reference_ids, reference_sheets=None):
        dataset = self.load(item)
        report = profile_dataset(dataset, config, references=references)
        folder = self.artifacts(item)
        # The catalogue publishes the completed artifact only after the write succeeds.
        temporary = folder / "profile.pending"
        with temporary.open("w", encoding="utf-8") as stream:
            stream.write(report.model_dump_json())
        if temporary.stat().st_size > PROFILE_LIMIT:
            temporary.unlink()
            raise AppError(413, "profile_artifact_too_large")
        (folder / "profile-config.json").write_text(config.model_dump_json(), encoding="utf-8")
        (folder / "profile-references.json").write_text(json.dumps(reference_ids), encoding="utf-8")
        (folder / "profile-reference-sheets.json").write_text(json.dumps(reference_sheets or {}), encoding="utf-8")
        temporary.replace(folder / "profile.json")
        return report

    def report(self, item):
        path = self.artifacts(item) / "profile.json"
        if item["state"] != "profile_ready" or not path.is_file():
            raise AppError(409, "profile_not_ready")
        return ProfileReport.model_validate_json(path.read_bytes())

    def cached_report(self, item):
        path = self.artifacts(item) / "profile.json"
        if item["state"] != "profile_ready" or not path.is_file():
            raise AppError(409, "profile_not_ready")
        return self._cached_profile(path, item.get("profile_revision"), path.stat().st_mtime_ns)

    @staticmethod
    @lru_cache(maxsize=1)
    def _cached_profile(path, revision, modified):
        return ProfileReport.model_validate_json(path.read_bytes())


def profile_view(report, *, offset, limit, column=None, category=None, severity=None, tool=None,
                 search: str | None = None, sort: str = "source"):
    recommendations = {item.issue_id: recommend_tools(item) for item in report.recommendations}
    issues = [item for item in report.issues if
              (column is None or column == item.column_id) and (category is None or category == item.category)
              and (severity is None or severity == item.severity) and
              (tool is None or tool in recommendations.get(item.issue_id, ()))]
    if search:
        term = search.casefold()
        issues = [item for item in issues if term in
                  f"{item.issue_id} {item.category.replace('_', ' ')} {item.column_id or ''}".casefold()]
    if sort == "affected":
        issues.sort(key=lambda item: (-item.affected_records, item.issue_id))
    elif sort == "category":
        issues.sort(key=lambda item: (item.category, item.issue_id))
    return {
        "metadata": report.metadata.model_dump(mode="json"), "overall_score": report.overall_score,
        "quality": {key: item.model_dump(mode="json") for key, item in report.quality.items()},
        "columns": [item.model_dump(mode="json") for item in report.columns],
        "categories": dict(Counter(item.category for item in report.issues)), "severity": report.severity_distribution,
        "exact_duplicate_rows": sum(item.affected_records for item in report.issues if item.category == "exact_duplicate"),
        "findings": len(report.issues), "filtered_findings": len(issues), "seconds": report.profiling_seconds,
        "warnings": report.warnings,
        "issues": [{"id": item.issue_id, "category": item.category, "column": item.column_id,
                    "affected": item.affected_records, "severity": item.severity,
                    "evidence": "[masked]", "tools": recommendations.get(item.issue_id, ()),
                    "review_status": "eligible" if recommendations.get(item.issue_id) else "review_only"}
                   for item in issues[offset:offset + limit]],
    }
