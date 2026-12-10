"""Load workspace-scoped evidence for on-demand business exports."""
from collections.abc import Iterable
import json
from threading import BoundedSemaphore
from uuid import UUID
from typing import TYPE_CHECKING

from ..reporting.business_report import ROW_LIMIT, TITLES, ReportEvidence, export_changes_xlsx, render_pdf
from ..reporting.profile_report import ProfileReport
from ..storage.governance_models import Authority
from .catalog import AppError

if TYPE_CHECKING:
    from .service import Application

SLOTS = BoundedSemaphore(1)
ADDITIONAL = {*TITLES, "changes-xlsx", "audit-full"}
RUN_BUSY = {"planning", "executing", "evaluating"}


def report_options(service: "Application", authority: Authority, run_id: UUID) -> dict:
    run = service.catalog.run(authority.workspace, run_id)
    folder = service.folder(run_id)
    ready = run["state"] not in RUN_BUSY
    ledger_ready = bool(run["ledger_id"]) and ready
    plan = (folder / "plan.json").is_file() and ready
    comparison = (folder / "quality.json").is_file() and ledger_ready
    published = {
        "profile-pdf": ledger_ready and plan, "quality-pdf": comparison, "plan-pdf": plan,
        "decisions-pdf": ledger_ready, "audit-pdf": ledger_ready, "summary-pdf": ledger_ready,
        "complete-pdf": ledger_ready and plan, "changes-xlsx": ledger_ready,
        "audit-full": ledger_ready,
    }
    reasons = {
        "profile-pdf": "A published plan with recorded profiling evidence is required.",
        "quality-pdf": "A validated before-and-after comparison is required.",
        "plan-pdf": "Generate a recommendation plan first.",
        "complete-pdf": "A published plan and recorded run history are required.",
    }
    return {
        "reports": {kind: {"available": bool(available), "reason": None if available else
                           "Wait for the active run to finish." if not ready else
                           reasons.get(kind, "Recorded run history is required.")}
                    for kind, available in published.items()},
    }


def sample(items: Iterable[dict]) -> tuple[list[dict], int]:
    result = []
    total = 0
    for item in items:
        total += 1
        if len(result) < ROW_LIMIT:
            result.append(item)
    return result, total


def dataset_quality_pdf(service: "Application", authority: Authority, dataset_id: UUID) -> tuple[bytes, str, str]:
    if not SLOTS.acquire(blocking=False):
        raise AppError(429, "business_report_busy")
    try:
        with service.lock:
            dataset = service.catalog.dataset(authority.workspace, dataset_id)
            if dataset["state"] != "profile_ready":
                raise AppError(409, "business_report_not_ready")
            profile = service.datasets.cached_report(dataset)
        evidence = ReportEvidence(
            dataset_id=str(dataset_id), run_id="N/A", state=dataset["state"], rows=profile.metadata.rows,
            columns=profile.metadata.columns, source_format=dataset["suffix"].lstrip("."),
            sheet=dataset["sheet"] if dataset["sheets"] else None, profile=profile,
            profile_stage="original assessment",
            history={"profile": {"total": len(profile.issues), "overall": profile.overall_score,
                                 "quality": {name: item.score for name, item in profile.quality.items()}}},
        )
        return render_pdf("profile-pdf", evidence), "application/pdf", "data-quality-report.pdf"
    finally:
        SLOTS.release()


def download_report(service: "Application", authority: Authority, run_id: UUID,
                    kind: str) -> tuple[bytes, str, str]:
    options = report_options(service, authority, run_id)["reports"]
    if not options[kind]["available"]:
        raise AppError(409, "business_report_not_ready")
    if not SLOTS.acquire(blocking=False):
        raise AppError(429, "business_report_busy")
    try:
        run = service.catalog.run(authority.workspace, run_id)
        if run["state"] in RUN_BUSY:
            raise AppError(409, "business_report_not_ready")
        dataset = service.catalog.dataset(authority.workspace, UUID(run["dataset_id"]))
        folder = service.folder(run_id)
        ledger = service.ledger(authority.workspace)
        ledger_id = UUID(run["ledger_id"]) if run["ledger_id"] else None
        evidence = ReportEvidence(
            dataset_id=run["dataset_id"], run_id=str(run_id), state=run["state"],
            rows=dataset["metadata"]["rows"], columns=dataset["metadata"]["columns"],
            source_format=dataset["suffix"].lstrip("."), sheet=dataset["sheet"] if dataset["sheets"] else None,
        )
        if kind == "changes-xlsx":
            return (export_changes_xlsx(evidence, ledger.export_changes(ledger_id)),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "masked-change-history.xlsx")
        if kind == "audit-full":
            body = json.dumps(list(ledger.export_audit(ledger_id)), ensure_ascii=True).encode("utf-8")
            return body, "application/json", "complete-masked-audit.json"

        if (folder / "plan.json").is_file():
            evidence.plan = json.loads((folder / "plan.json").read_bytes())
        if ledger_id:
            evidence.history = service.history(authority, run_id)
            # Core metrics must survive the legacy explanation view's combined record cap.
            for record_type in ("quality", "execution", "validation", "profile"):
                records = ledger.records(run=ledger_id, kind=record_type, limit=10)
                values = [row["record"] for row in records]
                evidence.history[record_type] = (values[0] if values else None) if record_type == "profile" else values
        if kind in {"profile-pdf", "complete-pdf"}:
            result = folder / "profile.json"
            with service.lock:
                current = service.catalog.dataset(authority.workspace, UUID(run["dataset_id"]))
                if not run["parent_run_id"] and current["state"] == "profile_ready" and (
                    current["profile_revision"] == run["profile_revision"]
                ):
                    evidence.profile = service.datasets.cached_report(current)
                    evidence.profile_stage = "original assessment"
            if evidence.profile is None and result.is_file() and run["state"] in {"completed", "rolled_back"}:
                evidence.profile = ProfileReport.model_validate_json(result.read_bytes())
                evidence.profile_stage = "recorded post-cleaning assessment"
        if kind in {"complete-pdf", "summary-pdf"} and (folder / "findings.json").is_file():
            evidence.remaining = json.loads((folder / "findings.json").read_bytes())
        if ledger_id and kind in {"complete-pdf", "audit-pdf"}:
            evidence.events, evidence.event_count = sample(ledger.export_audit(ledger_id))
            evidence.verified = evidence.history["integrity_verified"]
            evidence.reviews = service.catalog.reviews(run_id)
        if ledger_id and kind in {"complete-pdf", "decisions-pdf"}:
            evidence.changes, evidence.change_count = sample(ledger.export_changes(ledger_id))
        return render_pdf(kind, evidence), "application/pdf", TITLES[kind].lower().replace(" ", "-") + ".pdf"
    finally:
        SLOTS.release()
