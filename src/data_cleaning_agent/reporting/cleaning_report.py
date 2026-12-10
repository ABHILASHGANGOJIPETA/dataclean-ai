"""Before/after comparisons and spreadsheet-safe, exclusive export."""
from collections import defaultdict
from decimal import Decimal
import csv
from pathlib import Path
import unicodedata

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import BaseModel

from ..cleaning.models import ExecutionResult
from ..ingestion.loader import Dataset
from ..profiling.configuration import ProfilingConfig
from ..profiling.engine import profile_dataset
from .profile_report import ProfileReport


class Comparison(BaseModel):
    dimensions_before: tuple[int, int]
    dimensions_after: tuple[int, int]
    quality_before: dict[str, float | None]
    quality_after: dict[str, float | None]
    quality_delta: dict[str, float | None]
    overall_before: float | None
    overall_after: float | None
    missing_cells_before: int
    missing_cells_after: int
    exact_duplicate_rows_before: int
    exact_duplicate_rows_after: int
    rule_finding_entries_before: int
    rule_finding_entries_after: int
    resolved: list[str]
    remaining: list[tuple[str, str]]
    introduced: list[str]
    overall_after_all_columns: float | None = None
    quality_excludes_new_features: bool = False


def compare_reports(before: ProfileReport, after: ProfileReport) -> Comparison:
    def key(issue):
        return issue.category, issue.column_id, issue.evidence.get("rule_index")
    buckets = defaultdict(list)
    for issue in after.issues:
        buckets[key(issue)].append((issue.issue_id, set(issue.affected_row_ids)))
    resolved, remaining, matched = [], [], set()
    for issue in before.issues:
        rows = set(issue.affected_row_ids)
        choices = [(len(rows & candidates), identifier) for identifier, candidates in buckets[key(issue)]
                   if identifier not in matched and (not rows and not candidates or not rows.isdisjoint(candidates))]
        if choices:
            _, chosen = max(choices)
            matched.add(chosen)
            remaining.append((issue.issue_id, chosen))
        else:
            resolved.append(issue.issue_id)
    old = {k: v.score for k, v in before.quality.items()}
    new = {k: v.score for k, v in after.quality.items()}
    return Comparison(
        dimensions_before=(before.metadata.rows, before.metadata.columns),
        dimensions_after=(after.metadata.rows, after.metadata.columns), quality_before=old, quality_after=new,
        quality_delta={k: round(new[k] - old[k], 4) if old[k] is not None and new[k] is not None else None for k in old},
        overall_before=before.overall_score, overall_after=after.overall_score,
        missing_cells_before=before.quality["completeness"].violations,
        missing_cells_after=after.quality["completeness"].violations,
        exact_duplicate_rows_before=sum(i.affected_records for i in before.issues if i.category == "exact_duplicate"),
        exact_duplicate_rows_after=sum(i.affected_records for i in after.issues if i.category == "exact_duplicate"),
        rule_finding_entries_before=sum(i.category.startswith("rule_") for i in before.issues),
        rule_finding_entries_after=sum(i.category.startswith("rule_") for i in after.issues),
        resolved=resolved, remaining=remaining, introduced=[i.issue_id for i in after.issues if i.issue_id not in matched],
    )


def reprofile(before: ProfileReport, cleaned: Dataset, config: ProfilingConfig | None = None, *,
              references: dict[str, Dataset] | None = None):
    after = profile_dataset(cleaned, config, references=references)
    comparison = compare_reports(before, after)
    original = {column.column_id for column in before.columns}
    indexes = [index for index, col in enumerate(cleaned.column_ids) if col in original]
    if indexes and len(indexes) != len(cleaned.column_ids):
        positions = {old: new for new, old in enumerate(indexes)}
        retained = Dataset(cleaned.metadata.model_copy(update={"columns": len(indexes)}),
                           tuple(cleaned.headers[index] for index in indexes),
                           cleaned.frame.iloc[:, indexes], cleaned.row_ids,
                           tuple(cleaned.column_ids[index] for index in indexes),
                           tuple((row, positions[col]) for row, col in cleaned.formulas if col in positions))
        comparable = compare_reports(before, profile_dataset(retained, config, references=references))
        comparison = comparison.model_copy(update={
            "quality_after": comparable.quality_after, "quality_delta": comparable.quality_delta,
            "overall_after": comparable.overall_after, "overall_after_all_columns": after.overall_score,
            "quality_excludes_new_features": True,
        })
    return after, comparison


def _safe_cell(value, *, excel=False):
    if isinstance(value, str):
        # Test normalized prefixes while preserving original multilingual text.
        normalized = unicodedata.normalize("NFKC", value)
        prefix = "".join(ch for ch in normalized[:len(normalized) - len(normalized.lstrip())]
                         if ch in "\t\r\n")
        significant = normalized.lstrip()
        while significant and (significant[0].isspace() or unicodedata.category(significant[0]) in {"Cc", "Cf"}):
            significant = significant[1:]
        escaped = "'" + value if prefix or significant.startswith(("=", "+", "-", "@")) else value
        return ILLEGAL_CHARACTERS_RE.sub(lambda m: f"\\u{ord(m[0]):04x}", escaped) if excel else escaped
    if excel and isinstance(value, Decimal):
        # Excel numeric cells have limited decimal precision.
        return str(value) if len(value.as_tuple().digits) > 15 else value
    return value


def export_dataset(dataset: Dataset, path: Path) -> None:
    suffix = path.suffix.casefold()
    if suffix not in {".csv", ".xlsx"}:
        raise ValueError("Cleaned exports support CSV and XLSX.")
    if suffix == ".csv":
        with path.open("x", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([_safe_cell(value) for value in dataset.headers])
            writer.writerows([_safe_cell(val) for val in row] for row in dataset.frame.itertuples(index=False, name=None))
    else:
        with path.open("xb") as stream:
            book = Workbook(write_only=True)
            try:
                worksheet = book.create_sheet("Cleaned")
                worksheet.freeze_panes = "A2"
                worksheet.auto_filter.ref = f"A1:{get_column_letter(len(dataset.headers))}{len(dataset.row_ids) + 1}"
                fill = PatternFill("solid", fgColor="173650")
                font = Font(bold=True, color="FFFFFF")
                headings = []
                for index, header in enumerate(dataset.headers, 1):
                    samples = dataset.frame.iloc[:100, index - 1]
                    lengths = [len(str(value)) for value in samples if value is not None]
                    width = max([len(str(header or "")), *lengths]) + 3
                    worksheet.column_dimensions[get_column_letter(index)].width = max(13, min(48, width))
                    cell = WriteOnlyCell(worksheet, value=_safe_cell(header, excel=True))
                    cell.fill, cell.font, cell.alignment = fill, font, Alignment(vertical="center")
                    headings.append(cell)
                worksheet.row_dimensions[1].height = 22
                worksheet.append(headings)
                for row in dataset.frame.itertuples(index=False, name=None):
                    worksheet.append([_safe_cell(val, excel=True) for val in row])
                book.save(stream)
            finally:
                book.close()


def export_result(result: ExecutionResult, comparison: Comparison, directory: Path):
    artifacts = (
        ("cleaning_summary.json", result.model_dump_json(indent=2, exclude={"changes"})),
        ("masked_changes.json", result.model_dump_json(indent=2, include={"changes"})),
        ("quality_comparison.json", comparison.model_dump_json(indent=2)),
    )
    for name, content in artifacts:
        with (directory / name).open("x", encoding="utf-8") as stream:
            stream.write(content)
