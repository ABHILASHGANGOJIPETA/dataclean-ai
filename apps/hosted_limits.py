"""Resource limits and local-only application services for the hosted demo."""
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
from data_cleaning_agent.storage.governance_models import Authority

DEMO_LIMITS = DatasetLimits(bytes=256 * 1024, rows=300, columns=12, count=4)
WORKBOOK_EXPANSION = 4 * 1024 * 1024
MAX_RUNS = 6


def bound_workbook(path: Path) -> None:
    """Preflight every sheet, including sheets opened only during layout export."""
    sheets = area = 0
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
                    if sheets > 4:
                        raise AppError(413, "demo_worksheet_limit")
                    for event, node in nodes:
                        name = node.tag.rsplit("}", 1)[-1]
                        if event == "end":
                            node.clear()
                            continue
                        if name == "row" and int(node.get("r", 0)) > DEMO_LIMITS.rows + 1:
                            raise AppError(413, "demo_worksheet_limit")
                        ref = node.get("r") if name == "c" else node.get("ref") if name in {"dimension", "mergeCell"} else None
                        if ref:
                            left, top, right, bottom = range_boundaries(ref)
                            if None in (left, top, right, bottom) or right > DEMO_LIMITS.columns or bottom > DEMO_LIMITS.rows + 1:
                                raise AppError(413, "demo_worksheet_limit")
                            if name == "mergeCell":
                                area += (right - left + 1) * (bottom - top + 1)
                                if area > DEMO_LIMITS.rows * DEMO_LIMITS.columns * 2:
                                    raise AppError(413, "demo_worksheet_limit")
    except AppError:
        raise
    except (BadZipFile, DefusedXmlException, ParseError, StopIteration, ValueError, RuntimeError, OSError):
        raise IngestionError("The hosted workbook is malformed or unsupported.") from None


class DemoDatasetStore(DatasetStore):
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
        if any(isinstance(value, str) and len(value) > 1024 for value in chain(dataset.headers, values)):
            raise AppError(413, "demo_cell_limit")
        return dataset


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
            if len(self.catalog.runs(authority.workspace)) >= MAX_RUNS:
                raise AppError(429, "demo_run_limit")
            request = request.model_copy(update={"iteration_limit": min(request.iteration_limit, 3),
                                                 "affected_record_limit": min(request.affected_record_limit, 500)})
            return super().start_plan(authority, key, request)
