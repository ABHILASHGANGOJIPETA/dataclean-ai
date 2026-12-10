"""Resource limits and local-only application services for the hosted demo."""
from dataclasses import dataclass
from hashlib import file_digest
from itertools import chain
from pathlib import Path
import re
from threading import BoundedSemaphore
from zipfile import BadZipFile, ZipFile

from defusedxml.ElementTree import iterparse
from defusedxml.common import DefusedXmlException
from openpyxl.utils.cell import range_boundaries
from xml.etree.ElementTree import ParseError

from data_cleaning_agent.application.catalog import AppError
from data_cleaning_agent.application.contracts import PlanRequest
from data_cleaning_agent.application.datasets import DatasetLimits, DatasetStore
from data_cleaning_agent.application.service import Application
from data_cleaning_agent.ingestion.loader import IngestionError
from data_cleaning_agent.profiling.configuration import ProfilingConfig
from data_cleaning_agent.profiling.values import missing_kind
from data_cleaning_agent.storage.governance_models import Authority

MAX_SHEETS = 10
SHEET_CELLS = 30_000
DEMO_LIMITS = DatasetLimits(bytes=1024 * 1024, rows=5000, columns=50, count=4, cells=SHEET_CELLS)
WORKBOOK_CELLS = 60_000
WORKBOOK_EXPANSION = 8 * 1024 * 1024
SHEET_TEXT_CHARS = 1024 * 1024
MAX_RUNS = 6
WORKSPACE_PLAN_CELLS = 90_000


def upload_limits() -> dict[str, int]:
    return {"upload_limit_bytes": DEMO_LIMITS.bytes, "row_limit": DEMO_LIMITS.rows,
            "column_limit": DEMO_LIMITS.columns, "worksheet_limit": MAX_SHEETS,
            "worksheet_cell_limit": SHEET_CELLS, "workbook_cell_limit": WORKBOOK_CELLS}


def bound_workbook(path: Path) -> None:
    """Preflight every sheet, including sheets opened only during layout export."""
    sheets = workbook_cells = 0
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 128 or sum(entry.file_size for entry in entries) > WORKBOOK_EXPANSION:
                raise AppError(413, "demo_xlsx_expansion_limit")
            names = set(archive.namelist())
            if len(names) != len(entries):
                raise ValueError("Duplicate workbook archive entries")
            if any(name.lower().startswith(("xl/media/", "xl/embeddings/", "xl/activex/")) for name in names):
                raise AppError(422, "demo_embedded_workbook_content")
            for entry in entries:
                if not entry.filename.lower().endswith(".rels"):
                    continue
                with archive.open(entry) as stream:
                    for _, node in iterparse(stream):
                        kind = node.get("Type", "").rsplit("/", 1)[-1]
                        if kind in {"image", "oleObject", "package", "control"}:
                            raise AppError(422, "demo_embedded_workbook_content")
                        if kind == "worksheet":
                            target = node.get("Target", "")
                            if target.startswith("/xl/"):
                                target = target[4:]
                            if (node.get("TargetMode") == "External"
                                    or not re.fullmatch(r"worksheets/[A-Za-z0-9_.-]+\.xml", target)
                                    or "xl/" + target not in names
                                    or entry.filename != "xl/_rels/workbook.xml.rels"):
                                raise ValueError("Unsupported worksheet relationship")
            for entry in entries:
                if not entry.filename.lower().endswith(".xml"):
                    continue
                with archive.open(entry) as stream:
                    nodes = iterparse(stream, events=("start", "end"))
                    _, root = next(nodes)
                    if root.tag.rsplit("}", 1)[-1] != "worksheet":
                        continue
                    sheets += 1
                    if sheets > MAX_SHEETS:
                        raise AppError(413, "demo_worksheet_limit")
                    height = width = cells = merged = used = 0
                    for event, node in nodes:
                        name = node.tag.rsplit("}", 1)[-1]
                        if event == "end":
                            if name == "row":
                                root.clear()
                            node.clear()
                            continue
                        if name == "row":
                            row = int(node.get("r", 0))
                            if row < 1:
                                raise ValueError("Missing worksheet row coordinate")
                            height = max(height, row)
                            if height > DEMO_LIMITS.rows + 1:
                                raise AppError(413, "demo_worksheet_limit")
                        if name == "c":
                            cells += 1
                        ref = node.get("r") if name == "c" else node.get("ref") if name in {"dimension", "mergeCell"} else None
                        if name in {"c", "mergeCell"} and not ref:
                            raise ValueError("Missing worksheet cell coordinate")
                        if ref:
                            left, top, right, bottom = range_boundaries(ref)
                            if (None in (left, top, right, bottom) or not 1 <= left <= right <= DEMO_LIMITS.columns
                                    or not 1 <= top <= bottom <= DEMO_LIMITS.rows + 1):
                                raise AppError(413, "demo_worksheet_limit")
                            height, width = max(height, bottom), max(width, right)
                            if name == "mergeCell":
                                merged += (right - left + 1) * (bottom - top + 1)
                        # Headers don't count toward the data rectangle. Also bound
                        # repeated physical cells and work caused by overlapping merges.
                        used = max(max(0, height - 1) * width, max(0, cells - width), merged)
                        if used > SHEET_CELLS:
                            raise AppError(413, "demo_worksheet_cells")
                    workbook_cells += used
                    if workbook_cells > WORKBOOK_CELLS:
                        raise AppError(413, "demo_workbook_cells")
    except AppError:
        raise
    except (BadZipFile, DefusedXmlException, ParseError, StopIteration, ValueError, RuntimeError, OSError):
        raise IngestionError("The hosted workbook is malformed or unsupported.") from None


class DemoDatasetStore(DatasetStore):
    def __init__(self, catalog, limits):
        super().__init__(catalog, limits)
        self.masked_previews: dict[str, MaskedPreview] = {}

    def cached_report(self, item):
        # Keep temporary profiles out of the process-wide local workspace cache.
        return self.report(item)

    def register(self, key, path, name, authority, sheet=0):
        if path.suffix == ".xlsx":
            bound_workbook(path)
        return super().register(key, path, name, authority, sheet)

    def read_source(self, path, sheet):
        dataset = super().read_source(path, sheet)
        values = (value for row in dataset.frame.itertuples(index=False, name=None) for value in row)
        text_chars = 0
        for value in chain(dataset.headers, values):
            if isinstance(value, str):
                if len(value) > 1024:
                    raise AppError(413, "demo_cell_limit")
                text_chars += len(value)
                if text_chars > SHEET_TEXT_CHARS:
                    raise AppError(413, "demo_sheet_text_limit")
        return dataset

    def preview(self, item, offset: int, limit: int, *, source_row: int | None = None):
        key = item["id"]
        cached = self.masked_previews.get(key)
        if cached is None:
            dataset = self.load(item)
            cached = MaskedPreview(
                columns=[{"id": col, "name": str(name)[:120] if name is not None else ""}
                         for col, name in zip(dataset.column_ids, dataset.headers)],
                ids=dataset.row_ids,
                missing=tuple(bytes(missing_kind(value) is not None for value in row)
                              for row in dataset.frame.itertuples(index=False, name=None)),
            )
            self.masked_previews[key] = cached
        else:
            with self.source(item).open("rb") as stream:
                if file_digest(stream, "sha256").hexdigest() != item["metadata"]["fingerprint"]:
                    raise AppError(409, "dataset_source_changed")
        start, total = offset, len(cached.ids)
        if source_row is not None:
            start = source_row - 2
            total = int(0 <= start < total)
            limit = int(offset < total)
        return {"offset": offset, "limit": limit, "total": total, "columns": cached.columns,
                "rows": [{"id": cached.ids[index],
                          "values": [None if missing else "[masked]" for missing in cached.missing[index]]}
                         for index in range(start, min(start + limit, len(cached.ids)))]}


@dataclass(frozen=True)
class MaskedPreview:
    columns: list[dict[str, str]]
    ids: tuple[str, ...]
    missing: tuple[bytes, ...]


class DemoApplication(Application):
    def __init__(self, root: Path, slots: BoundedSemaphore):
        super().__init__(root, dataset_limits=DEMO_LIMITS, workers=1, slots=slots)
        self.datasets = DemoDatasetStore(self.catalog, DEMO_LIMITS)

    def provider_status(self):
        return {"live_enabled": False, "checked_at": None, "checks": [], "models": [], "hosted_demo": True}

    def storage(self, authority: Authority):
        return {"sqlite": "temporary_session", "astra_configured": False, "cloud_opt_in_enabled": False,
                "cloud_requests_on_refresh": False}

    def start_profile(self, authority, key, config: ProfilingConfig, references, reference_sheets=None):
        if len(config.rules) > 16 or len(references) + len(reference_sheets or {}) > 3:
            raise AppError(422, "demo_profile_limit")
        config = config.model_copy(update={"fuzzy_budget": min(config.fuzzy_budget, 1000)})
        return super().start_profile(authority, key, config, references, reference_sheets)

    def start_plan(self, authority: Authority, key, request: PlanRequest):
        if request.mode not in {"auto", "manual"} or request.confirm_live:
            raise AppError(403, "demo_offline_only")
        with self.lock:
            runs = self.catalog.runs(authority.workspace)
            if len(runs) >= MAX_RUNS:
                raise AppError(429, "demo_run_limit")
            sizes = {item["id"]: item["metadata"]["rows"] * item["metadata"]["columns"]
                     for item in self.catalog.datasets(authority.workspace)}
            prior_cells = sum(sizes.get(run["dataset_id"], 0) for run in runs)
            if prior_cells + sizes.get(str(key), 0) > WORKSPACE_PLAN_CELLS:
                raise AppError(429, "demo_plan_cells")
            request = request.model_copy(update={"iteration_limit": min(request.iteration_limit, 3),
                                                 "affected_record_limit": min(request.affected_record_limit, 500)})
            return super().start_plan(authority, key, request)
