"""Bounded local jobs over profiling, agent planning and governed execution."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import BoundedSemaphore, RLock
from time import perf_counter
from uuid import UUID, uuid4

from ..config import ConfigurationError, load_settings
from ..ingestion.loader import IngestionError
from ..planning.agent import Agent
from ..planning.contracts import Decision, Limits, State
from ..planning.coverage import finding_coverage
from ..planning.governed_run import GovernedRun, Grant
from ..planning.llm import StructuredReply
from ..profiling.configuration import ProfilingConfig
from ..reporting.cleaning_report import Comparison, export_dataset
from ..reporting.profile_report import ProfileReport
from ..reporting.workbook_export import LayoutUnavailable, export_preserving_layout
from ..reporting.governance_report import explain_run
from ..storage.backend import StorageError
from ..storage.governance_models import digest, now
from ..storage.ledger import Ledger, LedgerError
from ..storage.rule_memory import RuleMemory, RuleSpec, schema_signature
from .catalog import AppError, Catalog
from .datasets import DatasetLimits, DatasetStore, profile_view

ACTIVE = {"planning", "executing", "evaluating", "preview_ready", "awaiting_approval"}
SESSION_LIMIT = 8
VERSION = "0.7.2.4"
EXPORTS = {"csv": "cleaned.csv", "xlsx-table": "cleaned.xlsx", "xlsx-layout": "cleaned-layout.xlsx",
           "exports": "exports.json", "quality": "quality.json",
           "plan": "plan.json", "decisions": "decisions.json", "changes": "changes.json",
           "audit": "audit.json", "summary": "summary.json", "profile": "profile.json", "findings": "findings.json"}


def require(authority, permission):
    if permission not in authority.permissions:
        raise AppError(403, "permission_required")


def public(value):
    """Approval challenges are retained server-side."""
    if isinstance(value, dict):
        return {key: public(item) for key, item in value.items() if key not in {"token", "token_digest"}}
    if isinstance(value, (tuple, list)):
        return [public(item) for item in value]
    return value


def write_json(path, value):
    temp = path.with_name(path.name + ".pending")
    temp.write_text(json.dumps(public(value), separators=(",", ":"), ensure_ascii=True, allow_nan=False), encoding="utf-8")
    temp.replace(path)


def error_code(exc):
    if isinstance(exc, AppError):
        return exc.code
    if isinstance(exc, IngestionError):
        # Ingestion errors contain fixed messages or line numbers only.
        return "invalid_dataset"
    if isinstance(exc, LedgerError):
        known = {"consumed_plan", "fresh_approval_required", "rule_no_longer_available", "sqlite_transaction_failed",
                 "invalid_run_transition", "rollback_snapshot_unavailable", "unknown_operation"}
        return str(exc) if str(exc) in known else "local_governance_error"
    if isinstance(exc, StorageError):
        return "storage_unavailable"
    if isinstance(exc, (ValueError, TypeError, ArithmeticError)):
        return "invalid_configuration_or_result"
    return "job_failed"


class ManualPlanner:
    name = "manual"
    model = "deterministic-local-rules"

    def __init__(self, *, enhanced=False):
        self.enhanced = enhanced

    def generate_structured(self, prompt, schema, *, max_tokens):
        context = json.loads(prompt.split("\n", 1)[1])
        candidates = context["candidates"]
        configured = [item for item in candidates if item["tool"] and item["context_confirmed_locally"]]
        default = [item for item in candidates if not item["context_confirmed_locally"] and item["tool"] in
                   {"normalize_text", "resolve_duplicates", "remove_empty_rows", "convert_numeric"}]
        selected = (configured or default)[:context["max_operations"]]
        if self.enhanced:
            if len(configured) > context["max_operations"]:
                raise ValueError("configured_operation_limit")
            selected = list(configured)
            budget = context["max_affected_records"] - sum(item["affected"] for item in configured)
            priority = {"exact_duplicate": 0, "empty_row": 1, "numeric_stored_as_text": 2}
            reserved = {column for item in configured for column in item["targets"]}
            for item in sorted(default, key=lambda item: (priority.get(item["issue"], 3), item["candidate"])):
                if (item["affected"] <= budget and len(selected) < context["max_operations"]
                        and item["column"] not in reserved
                        and not (configured and item["tool"] in {"resolve_duplicates", "remove_empty_rows"})):
                    selected.append(item)
                    budget -= item["affected"]
            included = {item["candidate"] for item in selected}
            return StructuredReply(json.dumps({"decisions": [
                {"candidate": item["candidate"], "decision": "recommend" if item["candidate"] in included else "review",
                 "uncertainty": "low" if item["candidate"] in included else "high",
                 "rationale": ("trusted_context" if item["context_confirmed_locally"] else
                               "duplicate_evidence" if item["tool"] == "resolve_duplicates" else "observed_format")
                 if item["candidate"] in included else "insufficient_context"}
                for item in (selected + [item for item in candidates if item["candidate"] not in included])[:20]
            ]}))
        return StructuredReply(json.dumps({"decisions": [
            {"candidate": item["candidate"], "decision": "recommend", "uncertainty": "low",
             "rationale": "trusted_context" if item["context_confirmed_locally"] else
                          "duplicate_evidence" if item["tool"] == "resolve_duplicates" else "observed_format"}
            for item in selected
        ]}))


class Application:
    def __init__(self, root: Path, *, allow_live=False, allow_cloud=False, live_factory=None,
                 dataset_limits: DatasetLimits = DatasetLimits(), workers: int = 2,
                 slots: BoundedSemaphore | None = None):
        self.catalog = Catalog(root)
        self.datasets = DatasetStore(self.catalog, dataset_limits)
        self.catalog.recover()
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="cleaning-job")
        self.slots = slots if slots is not None else BoundedSemaphore(4)
        self.lock = RLock()
        self.sessions = {}
        self.live_factory = live_factory or self._configured_providers
        self.allow_live = allow_live
        self.allow_cloud = allow_cloud
        self.provider_checks = []
        self.provider_checked_at = None
        self.successful_live_models = set()

    def close(self):
        self.pool.shutdown(wait=True)

    def ledger(self, workspace):
        return Ledger(self.catalog.root / "governance.sqlite3", workspace)

    def folder(self, key):
        return self.catalog.root / "runs" / str(key)

    def _reserve(self):
        if not self.slots.acquire(blocking=False):
            raise AppError(429, "local_queue_full")

    def _submit(self, job, fails):
        def execute():
            try:
                job()
            except Exception as exc:
                fails(error_code(exc))
            finally:
                self.slots.release()
        try:
            self.pool.submit(execute)
        except RuntimeError:
            try:
                fails("local_worker_unavailable")
            finally:
                self.slots.release()
            raise AppError(503, "local_worker_unavailable") from None

    def watch(self, kind, key):
        started = now().isoformat()
        previous = perf_counter()
        stage = "queued"
        timings = {}

        def phase(next_stage):
            nonlocal stage, previous
            current = perf_counter()
            timings[stage] = timings.get(stage, 0) + current - previous
            stage, previous = next_stage, current
            self.catalog.progress(kind, key, {
                "phase": stage, "started_at": started, "updated_at": now().isoformat(),
                "seconds": {name: round(value, 4) for name, value in timings.items()},
            })

        phase("queued")
        return phase

    def _dataset_state(self, key, state, code=None):
        with self.catalog.tx() as db:
            db.execute("UPDATE app_datasets SET state=?,code=? WHERE id=?", (state, code, str(key)))

    def _run_state(self, key, state, code=None, *, ledger_id=None, revision=None):
        with self.catalog.tx() as db:
            db.execute("""UPDATE app_runs SET state=?,code=?,ledger_id=COALESCE(?,ledger_id),
                       revision=COALESCE(?,revision) WHERE id=?""",
                       (state, code, str(ledger_id) if ledger_id else None, revision, str(key)))

    def _load_references(self, workspace, ids):
        return {name: self.datasets.load(self.catalog.dataset(workspace, key)) for name, key in ids.items()}

    def _sheet_references(self, item, sheets):
        result = {}
        for alias, sheet in sheets.items():
            if not 0 <= sheet < len(item["sheets"]) or sheet == item["sheet"]:
                raise AppError(422, "invalid_reference_worksheet")
            data = self.datasets.read_source(self.datasets.source(item), sheet)
            if data.metadata.fingerprint != item["metadata"]["fingerprint"]:
                raise AppError(409, "dataset_source_changed")
            result[alias] = data
        return result

    def start_profile(self, authority, key, config, reference_ids, reference_sheets=None):
        require(authority, "execute")
        item = self.catalog.dataset(authority.workspace, key)
        reference_sheets = reference_sheets or {}
        if reference_sheets.keys() & reference_ids.keys():
            raise AppError(422, "duplicate_reference_alias")
        if any(not 0 <= sheet < len(item["sheets"]) or sheet == item["sheet"] for sheet in reference_sheets.values()):
            raise AppError(422, "invalid_reference_worksheet")
        if item["state"] == "profiling":
            return item
        with self.lock:
            current = self.catalog.dataset(authority.workspace, key)
            if current["state"] == "profiling":
                return current
            if any(run["state"] in ACTIVE for run in self.catalog.runs(authority.workspace, str(key))):
                raise AppError(409, "dataset_has_active_plan")
            for reference in reference_ids.values():
                self.catalog.dataset(authority.workspace, reference)
            request = [config.model_dump(mode="json"), {k: str(v) for k, v in reference_ids.items()}]
            if reference_sheets:
                request.append(reference_sheets)
            request_key = digest(request)
            if current["state"] == "profile_ready" and current["profile_request"] == request_key:
                return current
            self._reserve()
            try:
                self._dataset_state(key, "profiling")
                phase = self.watch("dataset", key)
            except Exception:
                self.slots.release()
                raise
            def job():
                phase("profiling_dataset")
                references = self._load_references(authority.workspace, reference_ids)
                references.update(self._sheet_references(item, reference_sheets))
                report = self.datasets.profile(item, config, references,
                                               {k: str(v) for k, v in reference_ids.items()}, reference_sheets)
                view = profile_view(report, offset=0, limit=0)
                write_json(self.datasets.artifacts(item) / "overview.json",
                           {name: view[name] for name in ("quality", "overall_score", "categories", "findings")})
                phase("completed")
                with self.catalog.tx() as db:
                    db.execute("UPDATE app_datasets SET state='profile_ready', code=NULL, profile_revision=?,profile_request=? WHERE id=?",
                               (uuid4().hex, request_key, str(key)))
            self._submit(job, lambda code: self._dataset_state(key, "failed", code))
        return self.catalog.dataset(authority.workspace, key)

    def _providers(self, mode):
        if mode == "manual":
            return ManualPlanner(), None
        if mode == "mock":
            from ..planning.agent_cli import ScriptedProvider

            return ScriptedProvider(), None
        providers, checks = self.live_factory()
        with self.lock:
            self.provider_checks = checks
            self.provider_checked_at = now().isoformat()
        return providers

    @staticmethod
    def _configured_providers():
        from ..planning.agent_cli import _available

        return _available()

    def start_plan(self, authority, key, request):
        require(authority, "execute")
        item = self.catalog.dataset(authority.workspace, key)
        if item["state"] != "profile_ready":
            raise AppError(409, "profile_not_ready")
        if request.mode == "live" and not (self.allow_live and request.confirm_live):
            raise AppError(403, "live_opt_in_required")
        with self.lock:
            item = self.catalog.dataset(authority.workspace, key)
            if item["state"] != "profile_ready":
                raise AppError(409, "profile_not_ready")
            active = next((row for row in self.catalog.runs(authority.workspace, str(key))
                           if row["state"] in ACTIVE and (row["mode"] == "mock") == (request.mode == "mock")), None)
            if active:
                if request.parent_run_id and active["parent_run_id"] != str(request.parent_run_id):
                    raise AppError(409, "another_plan_is_active")
                return active
            working = None
            iteration, iteration_limit = 1, request.iteration_limit
            if request.parent_run_id:
                parent = self.catalog.run(authority.workspace, request.parent_run_id)
                if str(key) != parent["dataset_id"] or parent["state"] != "completed":
                    raise AppError(409, "invalid_follow_up_run")
                iteration = int(parent["iteration"] or 1) + 1
                iteration_limit = int(parent["iteration_limit"] or 5)
                if iteration > iteration_limit:
                    raise AppError(409, "cleaning_iteration_limit_reached")
                _, previous = self._session(authority, request.parent_run_id)
                agent = previous.agent
                working = (agent.dataset, agent.profile, agent.config, agent.references, agent.engine.revision)
            while len(self.sessions) >= SESSION_LIMIT:
                retired = next((run_id for run_id, session in self.sessions.items()
                                if self.catalog.run(session.ledger.workspace, run_id)["state"] not in ACTIVE), None)
                if retired is None:
                    raise AppError(429, "session_limit_reached")
                self.sessions.pop(retired)
            self._reserve()
            new_id = str(uuid4())
            try:
                directory = self.folder(new_id)
                directory.mkdir(parents=True, exist_ok=False)
                with self.catalog.tx() as db:
                    if not item["profile_revision"]:
                        item["profile_revision"] = uuid4().hex
                        db.execute("UPDATE app_datasets SET profile_revision=? WHERE id=?",
                                   (item["profile_revision"], str(key)))
                    db.execute("""INSERT INTO app_runs
                       (id,workspace,dataset_id,owner,ledger_id,mode,state,code,revision,created,profile_revision,
                        source_fingerprint,parent_run_id,working_profile_revision,iteration,iteration_limit)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                               (new_id, authority.workspace, str(key), str(authority.subject), None,
                                request.mode, "planning", None, None, now().isoformat(), item["profile_revision"],
                                item["metadata"]["fingerprint"], str(request.parent_run_id) if working else None,
                                digest([item["profile_revision"], working[4]]) if working else item["profile_revision"],
                                iteration, iteration_limit))
                phase = self.watch("run", new_id)
            except Exception:
                self.slots.release()
                raise

            def job():
                phase("loading_dataset")
                if working:
                    phase("retrieving_findings")
                    data, report, config, references, _ = working
                else:
                    data = self.datasets.load(item)
                    phase("retrieving_findings")
                    report = self.datasets.cached_report(item)
                    config = ProfilingConfig.model_validate_json((self.datasets.artifacts(item) / "profile-config.json").read_bytes())
                    schedule = self.datasets.artifacts(item) / "profile-references.json"
                    references = self._load_references(authority.workspace, json.loads(schedule.read_text(encoding="utf-8"))) if schedule.is_file() else {}
                    sheet_schedule = self.datasets.artifacts(item) / "profile-reference-sheets.json"
                    if sheet_schedule.is_file():
                        references.update(self._sheet_references(item, json.loads(sheet_schedule.read_text(encoding="utf-8"))))
                external = request.mode == "live" or request.mode == "auto" and self.allow_live and request.confirm_live
                phase("checking_providers" if external else "preparing_context")
                try:
                    providers = self._providers("live" if external else request.mode) if external or request.mode != "auto" else (None, None)
                except ConfigurationError:
                    if request.mode != "auto":
                        raise
                    providers = (None, None)
                agent = Agent(data, report, *providers, config=config, references=references, source_path=self.datasets.source(item),
                              limits=Limits(affected_records=request.affected_record_limit),
                              local_fallback=ManualPlanner(enhanced=True) if request.mode == "auto" else None, progress=phase)
                session = GovernedRun(self.ledger(authority.workspace), agent)
                self._run_state(new_id, "planning", ledger_id=session.id)
                phase("retrieving_memory")
                result = session.propose(request.recipes, include_memory=request.include_memory, authority=authority)
                if external:
                    with self.lock:
                        self.successful_live_models.update(attempt.model for attempt in result.attempts
                                                           if attempt.status == "accepted")
                if result.state in {State.PREVIEW_READY, State.AWAITING_APPROVAL}:
                    with self.lock:
                        if len(self.sessions) >= SESSION_LIMIT:
                            raise AppError(429, "session_limit_reached")
                        self.sessions[new_id] = session
                phase("preparing_final_plan")
                self._publish_plan(new_id, session, result, request.mode, external=external)
                phase("completed")
            self._submit(job, lambda code: self._run_state(new_id, "failed", code))
        return self.catalog.run(authority.workspace, new_id)

    def _publish_plan(self, key, session, report, mode, *, external=False):
        plan = session.agent.plan
        view = public(report.model_dump(mode="json"))
        dataset = session.agent.dataset
        names = dict(zip(dataset.column_ids, dataset.headers))
        view["column_names"] = {col: str(name)[:120] if name is not None else ""
                                for col, name in names.items()}
        view["execution_id"] = str(plan.execution_id) if plan else None
        view["findings"] = finding_coverage(session.agent.profile, session.agent.candidates,
                                             report.decisions, column_names=view["column_names"],
                                             rejected=session.agent.preview_rejections)
        if mode == "manual":
            view["generation_requests"] = 0
        view["mode"] = mode
        accepted = next((attempt.provider for attempt in reversed(report.attempts) if attempt.status == "accepted"), None)
        view["planning_source"] = ("live_ai" if accepted in {"gemini", "groq"} else
                                   "scripted" if mode == "mock" else "local_fallback" if external and accepted == "manual"
                                   else "deterministic" if accepted == "manual" else "unavailable")
        view["memory"] = [
            {"rule": item.rule.reference, "issue": item.recipe.issue_id, "reason": item.reason}
            for item in (session.retrieval.matches if session.retrieval else ())
        ]
        view["plan"] = [
            {"id": op.id, "tool": op.tool, "issues": op.issue_ids, "columns": op.columns,
             "depends_on": op.depends_on, "parameter_names": sorted(op.parameters),
             "reviewed_parameters": safe_parameters(op.parameters)}
            for op in plan.ordered()
        ] if plan else []
        write_json(self.folder(key) / "plan.json", view)
        self._run_state(key, report.state.value, report.code, ledger_id=session.id,
                        revision=session._plan.fingerprint if session._plan else None)

    def plan_view(self, authority, key):
        run = self.catalog.run(authority.workspace, key)
        path = self.folder(key) / "plan.json"
        if not path.is_file():
            raise AppError(409, "plan_not_ready")
        payload = json.loads(path.read_text(encoding="utf-8"))
        reviews = self.catalog.reviews(key)
        decided = {review["operation"]: review["decision"] for review in reviews}
        required = {request["operation_id"] for request in payload["requests"]}
        by_id = {operation["id"]: operation for operation in payload["plan"]}
        for finding in payload.get("findings", {}).values():
            operations = finding.get("operation_ids", ())
            if any(decided.get(op) == "reject" for op in operations):
                finding["state"] = "rejected_by_user"
                finding["reason"] = "An operator rejected the proposed strategy."
            elif run["state"] == "awaiting_approval" and any(
                op in required and decided.get(op) != "approve" for op in operations
            ):
                finding["state"] = "awaiting_approval"
            finding["dependencies"] = sorted({dep for op in operations for dep in by_id[op]["depends_on"]})
        return {**payload, "run": run, "reviews": reviews,
                "source_fingerprint": self.catalog.dataset(authority.workspace, run["dataset_id"])["metadata"]["fingerprint"]}

    def _session(self, authority, key):
        run = self.catalog.run(authority.workspace, key)
        item = self.catalog.dataset(authority.workspace, run["dataset_id"])
        if run["profile_revision"] != item["profile_revision"] or run["source_fingerprint"] != item["metadata"]["fingerprint"]:
            raise AppError(409, "stale_or_closed_plan")
        session = self.sessions.get(str(key))
        if session is None:
            raise AppError(409, "live_session_unavailable")
        return run, session

    def review(self, authority, key, operation, request):
        require(authority, "execute")
        with self.lock:
            run, session = self._session(authority, key)
            if run["revision"] != request.revision or run["state"] not in {"awaiting_approval", "preview_ready"}:
                raise AppError(409, "stale_or_closed_plan")
            if operation not in session._plan.operations:
                raise AppError(404, "operation_not_found")
            if request.decision == "approve" and operation not in session.challenges():
                raise AppError(422, "operation_does_not_require_approval")
            if request.decision == "reject":
                session.reject(authority, operation_id=operation)
            with self.catalog.tx() as db:
                row = db.execute("SELECT principal,decision FROM app_reviews WHERE run_id=? AND operation=?",
                                 (str(key), operation)).fetchone()
                if row and row["decision"] != request.decision and request.decision != "reject":
                    raise AppError(409, "review_already_recorded")
                if row is None or row["decision"] != request.decision:
                    db.execute("""INSERT INTO app_reviews VALUES (?,?,?,?,?,?)
                               ON CONFLICT(run_id,operation) DO UPDATE SET decision=excluded.decision,
                               principal=excluded.principal,at=excluded.at""",
                               (str(key), operation, request.revision, str(authority.subject), request.decision, now().isoformat()))
            if request.decision == "reject":
                self._run_state(key, "needs_review", "operation_rejected")
        return self.catalog.reviews(key)

    def start_execution(self, authority, key, request):
        require(authority, "execute")
        with self.lock:
            run = self.catalog.run(authority.workspace, key)
            if request.revision != run["revision"]:
                raise AppError(409, "stale_or_closed_plan")
            if run["state"] in {"executing", "evaluating", "completed"}:
                return run
            if run["state"] not in {"awaiting_approval", "preview_ready"}:
                raise AppError(409, "stale_or_closed_plan")
            run, session = self._session(authority, key)
            expected = session.challenges()
            approved = {item["operation"]: item["principal"] for item in self.catalog.reviews(key)
                        if item["decision"] == "approve" and item["revision"] == request.revision}
            if set(approved) != set(expected):
                raise AppError(409, "fresh_approval_required")
            approvers = {op: self.catalog.approver(principal, authority.workspace) for op, principal in approved.items()}
            self._reserve()
            try:
                with self.catalog.tx() as db:
                    claimed = db.execute(
                        """UPDATE app_runs SET state='executing', code=NULL WHERE id=? AND workspace=?
                           AND state IN ('awaiting_approval','preview_ready') AND revision=?""",
                        (str(key), authority.workspace, request.revision),
                    ).rowcount
                if not claimed:
                    self.slots.release()
                    return self.catalog.run(authority.workspace, key)
                phase = self.watch("run", key)
            except Exception:
                self.slots.release()
                self._run_state(key, "failed", "execution_prepare_failed")
                raise

            def job():
                session.agent.progress = phase
                report = session.execute(authority, tuple(
                    Grant(operation_id=op, challenge=challenge) for op, challenge in expected.items()
                ), approvers=approvers)
                phase("preparing_reports")
                if report.state == State.COMPLETED:
                    self._run_state(key, "evaluating", "preparing_exports")
                    folder = self.folder(key)
                    data = session.agent.engine.snapshot()
                    try:
                        export_dataset(data, folder / "cleaned.csv")
                        export_dataset(data, folder / "cleaned.xlsx")
                    except (OSError, ValueError, RuntimeError):
                        raise AppError(500, "export_generation_failed") from None
                    self._export_layout(authority, key, data)
                    session.record_export()
                self._publish_result(key, authority, session, report)
                phase("completed")

            def failed(code):
                if self.catalog.run(authority.workspace, key)["state"] not in {"executing", "evaluating"}:
                    return
                try:
                    session.record_execution_failure(code)
                finally:
                    with self.catalog.tx() as db:
                        db.execute("""UPDATE app_runs SET state='failed',code=? WHERE id=?
                                   AND state IN ('executing','evaluating')""", (code, str(key)))

            self._submit(job, failed)
        return self.catalog.run(authority.workspace, key)

    def _publish_result(self, key, authority, session, report):
        folder = self.folder(key)
        history = explain_run(session.ledger, session.id, session_snapshot=session.snapshot)
        write_json(folder / "decisions.json", history)
        write_json(folder / "changes.json", history["masked_changes"])
        write_json(folder / "summary.json", report.model_dump(mode="json"))
        write_json(folder / "audit.json", [item.model_dump(mode="json") for item in session.ledger.audit(session.id)])
        if report.comparison:
            write_json(folder / "quality.json", report.comparison.model_dump(mode="json"))
            baseline = json.loads((folder / "plan.json").read_bytes())
            outcomes = {item.proposal_id: item for item in report.decisions}
            for finding in baseline["findings"].values():
                entries = [outcomes[op] for op in finding["operation_ids"] if op in outcomes]
                if entries:
                    finding["execution"] = ", ".join(sorted({item.execution for item in entries}))
                    failed = next((item for item in entries if item.execution in {"failure", "skipped"}), None)
                    if failed:
                        finding["state"] = "failed_validation"
                        finding["reason"] = failed.post_validation.replace("_", " ")
            cleaned = session.agent.dataset
            write_json(folder / "findings.json", finding_coverage(
                session.agent.profile, prior=baseline["findings"], comparison=report.comparison,
                column_names={col: str(header)[:120] if header is not None else ""
                              for col, header in zip(cleaned.column_ids, cleaned.headers)},
            ))
        if report.state == State.COMPLETED:
            session.agent.profile.export_json(folder / "profile.json")
        self._run_state(key, report.state.value, report.code)

    def follow_up_available(self, authority, key):
        run = self.catalog.run(authority.workspace, key)
        item = self.catalog.dataset(authority.workspace, run["dataset_id"])
        return (run["state"] == "completed" and str(key) in self.sessions
                and run["profile_revision"] == item["profile_revision"]
                and int(run["iteration"] or 1) < int(run["iteration_limit"] or 5))

    def dataset_strategies(self, authority, key):
        item = self.catalog.dataset(authority.workspace, key)
        if item["state"] != "profile_ready":
            raise AppError(409, "profile_not_ready")
        return finding_coverage(self.datasets.cached_report(item))

    def run_findings(self, authority, key):
        run = self.catalog.run(authority.workspace, key)
        folder = self.folder(key)
        if (folder / "findings.json").is_file():
            return json.loads((folder / "findings.json").read_bytes())
        if not (folder / "profile.json").is_file():
            return self.plan_view(authority, key).get("findings", {})
        # Old successful runs have a post-cleaning profile but no coverage artifact.
        after = ProfileReport.model_validate_json((folder / "profile.json").read_bytes())
        item = self.catalog.dataset(authority.workspace, run["dataset_id"])
        plan = self.plan_view(authority, key)
        if run["profile_revision"] != item["profile_revision"]:
            return finding_coverage(after, column_names=plan.get("column_names"))
        baseline = self.datasets.cached_report(item)
        prior = finding_coverage(baseline, decisions=tuple(Decision.model_validate(row) for row in plan["decisions"]))
        comparison = Comparison.model_validate_json((folder / "quality.json").read_bytes())
        return finding_coverage(after, prior=prior, comparison=comparison, column_names=plan.get("column_names"))

    def history(self, authority, key):
        run = self.catalog.run(authority.workspace, key)
        if not run["ledger_id"]:
            raise AppError(409, "run_history_not_ready")
        ledger = self.ledger(authority.workspace)
        session = self.sessions.get(str(key))
        result = explain_run(ledger, UUID(run["ledger_id"]), session_snapshot=session.snapshot if session else None)
        return public({"run": run, **result, "integrity_verified": ledger.verify_audit()})

    def audit(self, authority, key, *, offset, limit, operation=None, event=None, date_from=None, date_to=None):
        run = self.catalog.run(authority.workspace, key)
        if not run["ledger_id"]:
            raise AppError(409, "run_history_not_ready")
        ledger = self.ledger(authority.workspace)
        records = [item for item in ledger.audit(UUID(run["ledger_id"]), limit=10000) if
                   (not operation or item.operation_id == operation) and (not event or item.event == event) and
                   (not date_from or item.at.date() >= date_from) and (not date_to or item.at.date() <= date_to)]
        return {"total": len(records), "offset": offset,
                "items": [item.model_dump(mode="json") for item in records[offset:offset + limit]]}

    def rollback(self, authority, key, request):
        require(authority, "restore")
        with self.lock:
            run, session = self._session(authority, key)
            if run["revision"] != request.revision or run["state"] != "completed":
                raise AppError(409, "rollback_not_available")
            session.rollback(authority)
            self._run_state(key, "rolled_back", "rollback_complete")
        return self.history(authority, key)

    def _export_layout(self, authority, key, data):
        run = self.catalog.run(authority.workspace, key)
        item = self.catalog.dataset(authority.workspace, run["dataset_id"])
        folder = self.folder(key)
        result = {"layout_available": False, "layout_reason": None, "notes": []}
        if item["suffix"] == ".xlsx":
            temporary = folder / "layout.pending"
            try:
                notes = export_preserving_layout(self.datasets.source(item), self.datasets.load(item), data, temporary)
                temporary.replace(folder / "cleaned-layout.xlsx")
            except LayoutUnavailable as exc:
                result["layout_reason"] = str(exc)
            except (OSError, ValueError, TypeError, AttributeError, RuntimeError, KeyError):
                result["layout_reason"] = "The workbook layout could not be verified safely. Standard Table Format is available."
            else:
                result.update(layout_available=True, notes=notes)
            finally:
                temporary.unlink(missing_ok=True)
        write_json(folder / "exports.json", result)

    def export_options(self, authority, key):
        run = self.catalog.run(authority.workspace, key)
        item = self.catalog.dataset(authority.workspace, run["dataset_id"])
        path = self.folder(key) / "exports.json"
        status = json.loads(path.read_bytes()) if path.is_file() else {
            "layout_available": False, "layout_reason": "This run predates layout-preserving export. Generate and review a fresh plan.",
            "notes": [],
        }
        return {**status, "default_excel": "xlsx-layout" if item["suffix"] == ".xlsx" else "xlsx-table",
                "source_format": item["suffix"].lstrip(".")}

    def download(self, authority, key, kind):
        run = self.catalog.run(authority.workspace, key)
        if kind in {"csv", "xlsx", "xlsx-table", "xlsx-layout"} and run["state"] != "completed":
            raise AppError(409, "export_not_available_for_state")
        if kind in {"xlsx", "xlsx-layout"}:
            options = self.export_options(authority, key)
            kind = options["default_excel"] if kind == "xlsx" else kind
            if kind == "xlsx-layout" and not options["layout_available"]:
                raise AppError(409, "workbook_layout_unavailable")
        if kind not in EXPORTS:
            raise AppError(404, "export_not_found")
        path = self.folder(key) / EXPORTS[kind]
        if not path.is_file():
            raise AppError(404, "export_not_found")
        return path

    def storage(self, authority):
        try:
            with self.ledger(authority.workspace).transaction(write=False) as db:
                db.execute("SELECT 1").fetchone()
            local = "available"
        except StorageError:
            local = "unavailable"
        try:
            settings = load_settings()
            astra = bool(settings.astra_endpoint and settings.astra_token)
        except (ValueError, ConfigurationError):
            astra = False
        return {"sqlite": local, "astra_configured": astra, "cloud_opt_in_enabled": self.allow_cloud,
                "cloud_requests_on_refresh": False}

    def dataset_summary(self, authority, key):
        item = self.catalog.dataset(authority.workspace, key)
        path = self.datasets.artifacts(item) / "overview.json"
        value = json.loads(path.read_text(encoding="utf-8")) if item["state"] == "profile_ready" and path.is_file() else None
        return {"dataset": item, "profile": value}

    def provider_status(self):
        try:
            settings = load_settings()
            gemini, groq = bool(settings.gemini_key), bool(settings.groq_key)
        except (ValueError, ConfigurationError):
            gemini = groq = False
        return {"live_enabled": self.allow_live, "checked_at": self.provider_checked_at,
                "checks": self.provider_checks, "models": [
                    {"provider": "gemini", "configured": gemini, "model": "gemini-3.1-flash-lite",
                     "generation": "verified_in_session" if "gemini-3.1-flash-lite" in self.successful_live_models else "unverified"},
                    {"provider": "groq", "configured": groq, "model": "openai/gpt-oss-20b",
                     "generation": "verified_in_stage_5"},
                ]}

    def synchronize(self, authority, key):
        require(authority, "sync")
        if not self.allow_cloud:
            raise AppError(403, "cloud_opt_in_required")
        run = self.catalog.run(authority.workspace, key)
        if run["state"] != "completed" or not run["ledger_id"]:
            raise AppError(409, "run_not_ready_for_cloud_projection")
        from ..storage.cloud_sync import sync_configured

        return sync_configured(self.ledger(authority.workspace), UUID(run["ledger_id"]),
                               load_settings(), authority, enabled=True)

    def relevant(self, authority, key):
        item = self.catalog.dataset(authority.workspace, key)
        data = self.datasets.load(item)
        findings = self.datasets.report(item)
        outcome = RuleMemory(self.ledger(authority.workspace)).retrieve(data, findings)
        return {"matches": [{"rule": item.rule.reference, "issue": item.recipe.issue_id, "reason": item.reason}
                            for item in outcome.matches], "excluded": outcome.excluded}

    def quick_rule(self, authority, key, request):
        require(authority, "manage_rules")
        item = self.catalog.dataset(authority.workspace, key)
        data = self.datasets.load(item)
        report = self.datasets.report(item)
        issue = next((issue for issue in report.issues if issue.issue_id == request.issue), None)
        col = next((col for col in report.columns if col.column_id == request.column), None)
        if issue is None or col is None or issue.column_id != col.column_id or col.sensitive or (
            col.semantic_type not in {None, "category"} or (col.inferred_type != "categorical" and col.semantic_type != "category")
        ):
            raise AppError(422, "rule_scope_incompatible")
        return RuleMemory(self.ledger(authority.workspace)).create(RuleSpec(
            schema_signature=schema_signature(data), column_id=col.column_id, semantic="category",
            issue_category=issue.category, tool="map_categories", parameters={"mappings": request.mapping},
        ), authority)

    def overview(self, authority):
        datasets = self.catalog.datasets(authority.workspace)
        runs = self.catalog.runs(authority.workspace)
        profiles = []
        for item in datasets:
            path = self.datasets.artifacts(item) / "overview.json"
            if item["state"] == "profile_ready" and path.is_file():
                profiles.append((item, json.loads(path.read_text(encoding="utf-8"))))
        comparisons = []
        operations = pending = 0
        for run in runs:
            path = self.folder(run["id"]) / "quality.json"
            if path.is_file():
                comparisons.append(json.loads(path.read_text(encoding="utf-8")))
            path = self.folder(run["id"]) / "summary.json"
            if path.is_file():
                execution = json.loads(path.read_text(encoding="utf-8")).get("execution")
                if execution:
                    operations += sum(item["status"] == "success" for item in execution["operations"])
            if run["state"] == "awaiting_approval":
                session = self.sessions.get(run["id"])
                if session:
                    pending += len(session.challenges()) - sum(item["decision"] == "approve" for item in self.catalog.reviews(run["id"]))
        return {"datasets": len(datasets), "processed_rows": sum(item["metadata"]["rows"] for item, _ in profiles),
                "findings": sum(profile["findings"] for _, profile in profiles), "latest": profiles[0][1] if profiles else None,
                "completed_operations": operations, "pending_approvals": pending, "recent_runs": runs[:20],
                "latest_comparison": comparisons[0] if comparisons else None,
                "quality_history": [{"before": item["overall_before"], "after": item["overall_after"]}
                                    for item in reversed(comparisons)],
                "resolved": sum(len(item["resolved"]) for item in comparisons),
                "remaining": sum(len(item["remaining"]) for item in comparisons),
                "introduced": sum(len(item["introduced"]) for item in comparisons),
                "workspace_window": 200}


def safe_parameters(parameters):
    visible = {"trim", "collapse_spaces", "unicode_form", "comparison", "keep", "action", "method",
               "output", "decimal_separator", "thousands_separator", "percentage", "source", "target"}
    return {key: value if key in visible else "[local value]" for key, value in parameters.items()}
