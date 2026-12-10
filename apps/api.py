"""FastAPI transport for the local cleaning application."""
from contextlib import asynccontextmanager
from collections.abc import Callable
from datetime import date
import os
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from data_cleaning_agent.application.catalog import AppError
from data_cleaning_agent.application.contracts import (
    ConfirmRequest, PlanRequest, ProfileRequest, ReviewRequest, RuleRequest, RuleShortcut, RuleState, SheetSelection,
)
from data_cleaning_agent.application.datasets import UPLOAD_LIMIT, filename, profile_view
from data_cleaning_agent.application.local_access import root_path
from data_cleaning_agent.application.service import Application, VERSION, error_code, require
from data_cleaning_agent.cleaning.state import CleaningError
from data_cleaning_agent.config import ConfigurationError
from data_cleaning_agent.ingestion.loader import IngestionError
from data_cleaning_agent.storage.backend import StorageError
from data_cleaning_agent.storage.governance_models import Authority
from data_cleaning_agent.storage.ledger import LedgerError
from data_cleaning_agent.storage.rule_memory import RuleMemory

MESSAGES = {
    "demo_sessions_full": "The demo is at capacity. Try again later.",
    "demo_rate_limit": "The demo request limit was reached. Wait a minute before retrying.",
    "demo_session_expired": "The temporary workspace expired or the service restarted. Start a new session.",
    "demo_offline_only": "The public demo uses deterministic planning only.",
    "demo_worksheet_limit": "The workbook exceeds the worksheet count, row, or column limit shown on the upload screen.",
    "demo_worksheet_cells": "A worksheet exceeds the cell budget. Use fewer rows or columns.",
    "demo_workbook_cells": "The workbook exceeds the combined worksheet cell budget. Split it into smaller files.",
    "demo_xlsx_expansion_limit": "The workbook expands beyond the hosted archive limits. Split the workbook or simplify its formatting.",
    "demo_processing_busy": "The demo is processing another request. Wait for it to finish, then try again.",
    "demo_plan_cells": "This workspace reached its total cleaning-plan cell budget. Download your results before the session expires.",
    "demo_row_limit": "The CSV has more data rows than allowed. Reduce the row count or split the file.",
    "demo_column_limit": "The CSV has too many columns or no header. Check the column limit on the upload screen.",
    "demo_cell_limit": "A cell is longer than 1,024 characters. Shorten the text before uploading.",
    "demo_sheet_text_limit": "The worksheet contains too much text for the public demo. Split it into smaller sheets.",
    "demo_embedded_workbook_content": "The public demo accepts workbooks without embedded images, objects or controls.",
    "business_report_not_ready": "This report does not have enough recorded evidence yet. Check report availability for this run.",
    "business_report_busy": "Another report is being generated. Wait a moment and try again.",
    "business_report_failed": "The report could not be generated. Try again or download the technical JSON for this run.",
    "authentication_required": "Enter a provisioned local access token.",
    "invalid_access_token": "The local access token is invalid.",
    "permission_required": "This action needs a role with the appropriate workspace permission.",
    "profile_not_ready": "Finish profiling before requesting this action.",
    "fresh_approval_required": "Approve each required operation in the current plan before executing.",
    "stale_or_closed_plan": "Refresh the run and review the current plan.",
    "live_opt_in_required": "Enable live planning on the backend and confirm it for this request.",
    "cloud_opt_in_required": "Cloud synchronization requires backend opt-in and explicit confirmation.",
    "invalid_dataset": "The file is empty, malformed, unsupported, or over its structural limits.",
    "unsafe_filename": "Upload a file using its base name without path characters.",
    "payload_too_large": "Use a smaller file or request.",
    "local_queue_full": "The local queue is full. Wait for a running job to finish.",
    "live_session_unavailable": "This run has no live working copy. Review its durable history.",
    "consumed_plan": "This cleaning plan has already been claimed. Review run history before proceeding.",
    "restart_interrupted": "The backend restarted. Review the run before creating a new plan.",
}
JSON_LIMIT = 1024 * 1024
Offset = Annotated[int, Query(ge=0, le=1000000)]
PageSize = Annotated[int, Query(ge=1, le=100)]


def business_attachment(generate: Callable[[], tuple[bytes, str, str]]) -> Response:
    try:
        content, media_type, name = generate()
    except AppError:
        raise
    except (OSError, RuntimeError, ValueError, TypeError):
        raise AppError(500, "business_report_failed") from None
    return Response(content, media_type=media_type, headers={
        "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
    })


def problem(status, code):
    return JSONResponse({"error": {"code": code, "message": MESSAGES.get(code, code.replace("_", " ").capitalize() + ".")}},
                        status_code=status, headers={"WWW-Authenticate": "Bearer"} if status == 401 else None)


class RequestLimit:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_upload = scope["method"] == "POST" and scope["path"] == "/datasets"
        limit = UPLOAD_LIMIT if is_upload else JSON_LIMIT
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None:
            try:
                count = int(length)
            except ValueError:
                await problem(400, "invalid_content_length")(scope, receive, send)
                return
            if not 0 <= count <= limit:
                await problem(413, "payload_too_large")(scope, receive, send)
                return
        received = 0

        async def bounded():
            nonlocal received
            message = await receive()
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(status_code=413, detail="payload_too_large")
            return message

        await self.app(scope, bounded, send)


def create_app(root: Path | None = None, *, allow_live=None, allow_cloud=None, live_factory=None, hosted=False):
    @asynccontextmanager
    async def lifespan(app):
        app.state.service = Application(
            root or root_path(),
            allow_live=os.environ.get("CLEANING_APP_ENABLE_LIVE") == "1" if allow_live is None else allow_live,
            allow_cloud=os.environ.get("CLEANING_APP_ENABLE_CLOUD") == "1" if allow_cloud is None else allow_cloud,
            live_factory=live_factory,
        )
        try:
            yield
        finally:
            app.state.service.close()

    app = FastAPI(title="Explainable Data Cleaning", version=VERSION, lifespan=None if hosted else lifespan,
                  docs_url=None if hosted else "/docs", redoc_url=None if hosted else "/redoc",
                  openapi_url=None if hosted else "/openapi.json", redirect_slashes=not hosted)
    if not hosted:
        app.add_middleware(RequestLimit)
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"] + (["testserver"] if root else []))
    bearer = HTTPBearer(auto_error=False)

    def service(request: Request):
        return request.state.demo_service if hosted else request.app.state.service

    def authenticate(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if hosted:
            return request.state.demo_authority
        return service(request).catalog.identity(credentials.credentials if credentials else None)

    User = Annotated[Authority, Depends(authenticate)]
    Svc = Annotated[Application, Depends(service)]

    def verify_run_scope(run_id: UUID, user: User, svc: Svc, dataset_id: UUID | None = None):
        if dataset_id is not None:
            row = svc.catalog.run(user.workspace, run_id)
            if row["dataset_id"] != str(dataset_id):
                raise AppError(404, "run_not_found")

    @app.exception_handler(AppError)
    async def app_error(request, exc):
        return problem(exc.status, exc.code)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return problem(422, "invalid_request")

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return problem(exc.status_code, "payload_too_large" if exc.status_code == 413 else "request_rejected")

    @app.exception_handler(IngestionError)
    async def invalid_data(request, exc):
        if hosted:
            if str(exc) == "CSV exceeds the row limit.":
                return problem(422, "demo_row_limit")
            if str(exc) == "CSV has no header or exceeds the column limit.":
                return problem(422, "demo_column_limit")
            if str(exc) in {"CSV exceeds the cell limit.", "Worksheet exceeds the cell limit."}:
                return problem(413, "demo_worksheet_cells")
        return problem(422, "invalid_dataset")

    @app.exception_handler(LedgerError)
    async def ledger_error(request, exc):
        code = error_code(exc)
        return problem(503 if code == "sqlite_transaction_failed" else 409, code)

    @app.exception_handler(StorageError)
    async def storage_error(request, exc):
        return problem(503, "storage_unavailable")

    @app.exception_handler(ConfigurationError)
    async def config_error(request, exc):
        return problem(503, "provider_configuration_invalid")

    @app.exception_handler(PermissionError)
    async def permission_error(request, exc):
        return problem(403, "permission_required")

    @app.exception_handler(ValueError)
    async def value_error(request, exc):
        return problem(409 if isinstance(exc, CleaningError) else 422,
                       "rollback_or_cleaning_unavailable" if isinstance(exc, CleaningError) else "invalid_configuration_or_result")

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        return problem(500, "internal_operation_failed")

    @app.get("/health", tags=["System"])
    def health():
        return {"status": "ok", "version": VERSION}

    @app.get("/me", tags=["System"])
    def whoami(user: User):
        return {"subject": str(user.subject), "workspace": user.workspace, "permissions": sorted(user.permissions)}

    @app.get("/system/providers", tags=["System"])
    def providers(user: User, svc: Svc):
        return svc.provider_status()

    @app.get("/system/storage", tags=["System"])
    def storage(user: User, svc: Svc):
        return svc.storage(user)

    @app.get("/system/capabilities", tags=["System"])
    def capabilities(user: User, svc: Svc):
        from data_cleaning_agent.cleaning.registry import REGISTRY

        limits = svc.datasets.limits
        return {"version": VERSION, "formats": ["csv", "xlsx"], "upload_limit_bytes": limits.bytes,
                "row_limit": limits.rows, "column_limit": limits.columns, "workers": 1 if hosted else 2,
                "local_queue_capacity": 1 if hosted else 4,
                "modes": ["auto", "manual"] if hosted else ["manual", "mock", "live"], "tools": [
                    {"id": key, "description": tool.description, "risk": tool.risk.value,
                     "parameter_schema": tool.parameters.model_json_schema()} for key, tool in REGISTRY.items()
                ]}

    @app.get("/overview", tags=["System"])
    def overview(user: User, svc: Svc):
        return svc.overview(user)

    @app.post("/datasets", status_code=201, tags=["Datasets"], openapi_extra={"requestBody": {
        "required": True, "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}
    }})
    async def upload(request: Request, user: User, svc: Svc,
                     name: Annotated[str, Query(min_length=1, max_length=180)],
                     sheet: Annotated[int, Query(ge=0, le=2047)] = 0):
        require(user, "execute")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/octet-stream":
            raise AppError(415, "send_binary_upload")
        suffix = filename(name)
        key, path = svc.datasets.allocate(suffix)
        try:
            with path.open("xb") as stream:
                async for chunk in request.stream():
                    stream.write(chunk)
            return await run_in_threadpool(svc.datasets.register, key, path, name, user, sheet)
        except BaseException:
            svc.datasets.discard(path)
            raise

    @app.get("/datasets", tags=["Datasets"])
    def datasets(user: User, svc: Svc):
        return svc.catalog.datasets(user.workspace)

    @app.get("/datasets/{dataset_id}", tags=["Datasets"])
    def metadata(dataset_id: UUID, user: User, svc: Svc):
        row = svc.catalog.dataset(user.workspace, dataset_id)
        return {**row, "job": svc.catalog.progress("dataset", dataset_id)}

    @app.get("/datasets/{dataset_id}/summary", tags=["Datasets"])
    def dataset_summary(dataset_id: UUID, user: User, svc: Svc):
        return svc.dataset_summary(user, dataset_id)

    @app.post("/datasets/{dataset_id}/sheet", tags=["Datasets"])
    def select_sheet(dataset_id: UUID, payload: SheetSelection, user: User, svc: Svc):
        require(user, "execute")
        return svc.datasets.select_sheet(user, svc.catalog.dataset(user.workspace, dataset_id), payload.index)

    @app.get("/datasets/{dataset_id}/preview", tags=["Datasets"])
    def preview(dataset_id: UUID, user: User, svc: Svc, offset: Offset = 0, limit: PageSize = 25,
                source_row: Annotated[int | None, Query(ge=2, le=100001)] = None):
        return svc.datasets.preview(svc.catalog.dataset(user.workspace, dataset_id), offset, limit, source_row=source_row)

    @app.post("/datasets/{dataset_id}/profile", status_code=202, tags=["Datasets"])
    def start_profile(dataset_id: UUID, user: User, svc: Svc, payload: ProfileRequest):
        return svc.start_profile(user, dataset_id, payload.config, payload.references, payload.reference_sheets)

    @app.get("/datasets/{dataset_id}/profile", tags=["Datasets"])
    def profile(dataset_id: UUID, user: User, svc: Svc, offset: Offset = 0, limit: PageSize = 25,
                column: str | None = None, category: str | None = None, severity: str | None = None, tool: str | None = None,
                search: Annotated[str | None, Query(max_length=120)] = None,
                sort: Literal["source", "affected", "category"] = "source"):
        report = svc.datasets.cached_report(svc.catalog.dataset(user.workspace, dataset_id))
        return profile_view(report, offset=offset, limit=limit, column=column, category=category,
                            severity=severity, tool=tool, search=search, sort=sort)

    @app.get("/datasets/{dataset_id}/strategies", tags=["Plans"])
    def dataset_strategies(dataset_id: UUID, user: User, svc: Svc):
        return svc.dataset_strategies(user, dataset_id)

    @app.get("/datasets/{dataset_id}/downloads/profile-pdf", tags=["Exports"])
    def dataset_quality_report(dataset_id: UUID, user: User, svc: Svc):
        from data_cleaning_agent.application.business_exports import dataset_quality_pdf

        return business_attachment(lambda: dataset_quality_pdf(svc, user, dataset_id))

    @app.post("/datasets/{dataset_id}/plans", status_code=202, tags=["Plans"])
    def plan(dataset_id: UUID, payload: PlanRequest, user: User, svc: Svc):
        return svc.start_plan(user, dataset_id, payload)

    @app.get("/runs", tags=["Runs"])
    def runs(user: User, svc: Svc, dataset_id: UUID | None = None, history: bool = True):
        if dataset_id is None:
            return svc.catalog.runs(user.workspace)
        row = svc.catalog.dataset(user.workspace, dataset_id)
        if not history and not row["profile_revision"]:
            return []
        return svc.catalog.runs(user.workspace, str(dataset_id),
                                active_revision=None if history else row["profile_revision"])

    @app.get("/runs/{run_id}", tags=["Runs"], dependencies=[Depends(verify_run_scope)])
    def run(run_id: UUID, user: User, svc: Svc):
        row = svc.catalog.run(user.workspace, run_id)
        return {**row, "job": svc.catalog.progress("run", run_id)}

    @app.get("/runs/{run_id}/plan", tags=["Plans"], dependencies=[Depends(verify_run_scope)])
    def read_plan(run_id: UUID, user: User, svc: Svc):
        return svc.plan_view(user, run_id)

    @app.get("/runs/{run_id}/approvals", tags=["Runs"], dependencies=[Depends(verify_run_scope)])
    def approvals(run_id: UUID, user: User, svc: Svc):
        view = svc.plan_view(user, run_id)
        return {"requirements": view["requests"], "reviews": view["reviews"], "revision": view["run"]["revision"]}

    @app.post("/runs/{run_id}/operations/{operation}/review", tags=["Runs"], dependencies=[Depends(verify_run_scope)])
    def review(run_id: UUID, operation: str, payload: ReviewRequest, user: User, svc: Svc):
        return svc.review(user, run_id, operation, payload)

    @app.post("/runs/{run_id}/execute", status_code=202, tags=["Runs"], dependencies=[Depends(verify_run_scope)])
    def execute(run_id: UUID, payload: ConfirmRequest, user: User, svc: Svc):
        return svc.start_execution(user, run_id, payload)

    @app.post("/runs/{run_id}/rollback", tags=["Runs"], dependencies=[Depends(verify_run_scope)])
    def rollback(run_id: UUID, payload: ConfirmRequest, user: User, svc: Svc):
        return svc.rollback(user, run_id, payload)

    @app.get("/runs/{run_id}/history", tags=["Governance"], dependencies=[Depends(verify_run_scope)])
    def history(run_id: UUID, user: User, svc: Svc):
        return svc.history(user, run_id)

    @app.get("/runs/{run_id}/validation", tags=["Governance"], dependencies=[Depends(verify_run_scope)])
    def validation(run_id: UUID, user: User, svc: Svc):
        view = svc.history(user, run_id)
        return {**{key: view[key] for key in ("run", "quality", "validation", "execution", "rollback")},
                "follow_up_available": svc.follow_up_available(user, run_id)}

    @app.get("/runs/{run_id}/findings", tags=["Governance"], dependencies=[Depends(verify_run_scope)])
    def run_findings(run_id: UUID, user: User, svc: Svc):
        return svc.run_findings(user, run_id)

    @app.get("/runs/{run_id}/audit", tags=["Governance"], dependencies=[Depends(verify_run_scope)])
    def audit(run_id: UUID, user: User, svc: Svc, offset: Offset = 0, limit: PageSize = 25,
              operation: str | None = None, event: str | None = None, date_from: date | None = None, date_to: date | None = None):
        return svc.audit(user, run_id, offset=offset, limit=limit, operation=operation, event=event,
                         date_from=date_from, date_to=date_to)

    @app.get("/runs/{run_id}/export-options", tags=["Exports"], dependencies=[Depends(verify_run_scope)])
    def export_options(run_id: UUID, user: User, svc: Svc):
        return svc.export_options(user, run_id)

    @app.get("/runs/{run_id}/report-options", tags=["Exports"], dependencies=[Depends(verify_run_scope)])
    def business_report_options(run_id: UUID, user: User, svc: Svc):
        from data_cleaning_agent.application.business_exports import report_options

        return report_options(svc, user, run_id)

    @app.get("/runs/{run_id}/downloads/{kind}", tags=["Exports"], dependencies=[Depends(verify_run_scope)])
    def download(run_id: UUID, kind: str, user: User, svc: Svc):
        if kind.endswith(("-pdf", "-xlsx")) or kind == "audit-full":
            from data_cleaning_agent.application.business_exports import ADDITIONAL, download_report

            if kind not in ADDITIONAL:
                raise AppError(404, "export_not_found")
            return business_attachment(lambda: download_report(svc, user, run_id, kind))
        path = svc.download(user, run_id, kind)
        return FileResponse(path, filename=path.name, headers={"Cache-Control": "no-store"})

    @app.post("/runs/{run_id}/sync", tags=["Governance"], dependencies=[Depends(verify_run_scope)])
    def synchronize(run_id: UUID, payload: ConfirmRequest, user: User, svc: Svc):
        run = svc.catalog.run(user.workspace, run_id)
        if run["revision"] != payload.revision:
            raise AppError(409, "stale_or_closed_plan")
        return svc.synchronize(user, run_id)

    def public_rule(item):
        return item.model_dump(mode="json", exclude={"spec": {"parameters"}})

    @app.get("/rules", tags=["Memory"])
    def rules(user: User, svc: Svc):
        return [public_rule(item) for item in RuleMemory(svc.ledger(user.workspace)).history()]

    @app.get("/datasets/{dataset_id}/rules", tags=["Memory"])
    def relevant_rules(dataset_id: UUID, user: User, svc: Svc):
        return svc.relevant(user, dataset_id)

    @app.post("/datasets/{dataset_id}/rules", status_code=201, tags=["Memory"])
    def create_scoped_rule(dataset_id: UUID, payload: RuleShortcut, user: User, svc: Svc):
        return public_rule(svc.quick_rule(user, dataset_id, payload))

    @app.post("/rules", status_code=201, tags=["Memory"])
    def create_rule(payload: RuleRequest, user: User, svc: Svc):
        require(user, "manage_rules")
        return public_rule(RuleMemory(svc.ledger(user.workspace)).create(payload.specification, user))

    @app.post("/rules/{rule_id}/versions", status_code=201, tags=["Memory"])
    def version_rule(rule_id: UUID, payload: RuleRequest, user: User, svc: Svc):
        require(user, "manage_rules")
        return public_rule(RuleMemory(svc.ledger(user.workspace)).create(payload.specification, user, rule_id))

    @app.post("/rules/{rule_id}/versions/{version}/state", tags=["Memory"])
    def rule_state(rule_id: UUID, version: int, payload: RuleState, user: User, svc: Svc):
        require(user, "manage_rules")
        return public_rule(RuleMemory(svc.ledger(user.workspace)).change_state(rule_id, version, payload.status, user))

    return app


app = create_app()
