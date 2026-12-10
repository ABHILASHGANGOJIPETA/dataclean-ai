"""Validate, preview, approve and apply allowlisted operations on an isolated copy."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import DecimalException
from hashlib import file_digest, sha256
import json
from pathlib import Path
from threading import RLock
from time import perf_counter

from pydantic import ValidationError

from ..ingestion.loader import Dataset
from ..profiling.configuration import ProfilingConfig
from ..profiling.values import identifier_lexeme
from ..reporting.profile_report import ProfileReport
from ..validation.rules import evaluate
from .models import (
    Approval, ChangeRecord, ExecutionResult, OperationResult, Plan, Preview, Risk, RiskPolicy,
    RollbackMetadata, ValidationResult,
)
from .registry import REGISTRY, recommend_tools, risk_for
from .state import CleaningError, Patch, Working


def _digest(value) -> str:
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return sha256(data.encode()).hexdigest()


@dataclass(repr=False)
class LocalAudit:
    change: ChangeRecord
    original: object
    new: object
    reason: str
    parameters: dict


class CleaningEngine:
    def __init__(
        self, dataset: Dataset, profile: ProfileReport, *, source_path: Path | None = None,
        policy: RiskPolicy | None = None, guard: ProfilingConfig | None = None,
        references: dict[str, Dataset] | None = None, pseudonym_key: bytes | None = None,
    ):
        if profile.metadata != dataset.metadata or tuple(item.column_id for item in profile.columns) != dataset.column_ids:
            raise CleaningError("profile_does_not_match_source")
        self._original = dataset
        self._working = self._state(dataset, references or {}, pseudonym_key)
        self._initial_revision = self._working.revision()
        self._report = profile.model_copy(deep=True)
        self._issues = {issue.issue_id: issue for issue in self._report.issues}
        self._recommendations = {item.issue_id: item for item in self._report.recommendations}
        self._source_path = source_path
        self._policy = policy or RiskPolicy()
        self._guard = guard.model_copy(deep=True) if guard else None
        self._runs = set()
        self._undo = None
        self._audit = ()
        self._lock = RLock()

    @staticmethod
    def _state(dataset, references, key):
        state = Working(dataset)
        state.references = {name: Working(value).snapshot() for name, value in references.items()}
        state.pseudonym_key = key
        if key is not None and len(key) < 32:
            raise CleaningError("pseudonym_key_requires_32_bytes")
        return state

    @property
    def revision(self):
        with self._lock:
            return self._working.revision()

    def snapshot(self):
        with self._lock:
            return self._working.snapshot()

    def _check_source(self):
        if Working(self._original).revision() != self._initial_revision:
            raise CleaningError("stale_source_dataset")
        if self._source_path is not None:
            try:
                with self._source_path.open("rb") as stream:
                    fingerprint = file_digest(stream, "sha256").hexdigest()
            except OSError:
                raise CleaningError("source_unreadable") from None
            if fingerprint != self._original.metadata.fingerprint:
                raise CleaningError("stale_source_file")

    def _check(self, plan):
        self._check_source()
        run_id = _digest(plan.model_dump(mode="json"))
        if run_id in self._runs:
            raise CleaningError("plan_already_executed")
        if plan.fingerprint != self._original.metadata.fingerprint or plan.revision != self.revision:
            raise CleaningError("stale_plan")
        try:
            ordered = plan.ordered()
        except ValueError:
            raise CleaningError("invalid_plan_dependencies") from None
        return run_id, ordered

    def _scope(self, state, op, tool):
        from .features import FEATURE_REQUEST

        if op.tool == "derive_column":
            if op.issue_ids != (FEATURE_REQUEST,):
                raise CleaningError("feature_request_required")
            selected = set(state.frame.index) if op.rows is None else set(op.rows)
            if not selected <= set(state.frame.index):
                raise CleaningError("invalid_target_rows")
            return tuple(row for row in state.frame.index if row in selected), set(op.columns)
        issues = []
        for issue_id in op.issue_ids:
            issue = self._issues.get(issue_id)
            recommendation = self._recommendations.get(issue_id)
            if issue is None or recommendation is None or issue.category not in tool.issue_categories or (
                op.tool not in recommend_tools(recommendation)
                # A typed rule can authorize any matching type conversion.
                and issue.category != "rule_type"
            ):
                raise CleaningError("unsupported_tool_for_issue")
            issues.append(issue)
        position = set(state.frame.index)
        allowed_columns = {issue.column_id for issue in issues if issue.column_id is not None}
        if op.columns and (not set(op.columns) <= set(state.frame.columns)
                           or allowed_columns and not set(op.columns) <= allowed_columns):
            raise CleaningError("invalid_target_columns")
        if op.tool not in {"align_schema", "remove_empty_rows", "resolve_duplicates", "merge_records"} and not op.columns:
            raise CleaningError("target_columns_required")
        candidates = {row for issue in issues for row in issue.affected_row_ids}
        if op.rows is not None and (not set(op.rows) <= position or candidates and not set(op.rows) <= candidates):
            raise CleaningError("invalid_target_rows")
        selected = set(op.rows) if op.rows is not None else candidates or position
        rows = tuple(row for row in state.frame.index if row in selected)
        if not rows and op.tool != "align_schema":
            raise CleaningError("no_target_rows_remaining")
        return rows, allowed_columns

    def _violations(self, state):
        if not self._guard or not self._guard.rules:
            return set()
        dataset = state.snapshot()
        return {(result.rule_index, dataset.row_ids[index], dataset.column_ids[result.column])
                for result in evaluate(dataset, self._guard.rules, state.references) for index in result.failures}

    @staticmethod
    def _fork(state):
        # A patch replaces the frame instead of mutating the shared input.
        trial = Working.__new__(Working)
        trial.__dict__ = state.__dict__.copy()
        trial.__dict__.pop("_validated_violations", None)
        return trial

    def _prepare(self, state, op, run_id, baseline):
        tool = REGISTRY.get(op.tool)
        if tool is None:
            raise CleaningError("unknown_tool")
        params = tool.parameters.model_validate(op.parameters)
        rows, allowed_columns = self._scope(state, op, tool)
        if op.tool == "align_schema":
            restricted = set(params.rename) | set(params.drop)
            if allowed_columns and not restricted <= allowed_columns:
                raise CleaningError("invalid_target_columns")
        protected = {col.column_id for col in self._report.columns if col.sensitive or
                     col.semantic_type in {"identifier", "email", "phone", "name", "postal_code"}}
        if op.tool == "derive_column" and protected.intersection(params.sources):
            raise CleaningError("protected_feature_source")
        if op.tool == "reconcile_business_values" and params.method in {"join_text", "split_text"} and (
            protected.intersection((*params.operands, *op.columns))
        ):
            raise CleaningError("protected_text_derivation")
        identifier_columns = {col.column_id for col in self._report.columns if col.semantic_type == "identifier"}
        if op.tool == "convert_numeric" and not params.flags_only and (
            identifier_columns.intersection((*op.columns, params.currency_column))
        ):
            raise CleaningError("identifier_numeric_conversion_forbidden")
        special_imputation = op.tool == "impute_missing" and bool(protected.intersection(op.columns) or any(
            any(isinstance(value, str) and identifier_lexeme(value.strip()) for value in state.frame[col])
            for col in op.columns
        ))
        risk = Risk.HIGH if op.tool in self._policy.escalate_tools else risk_for(tool, params)
        require = risk != Risk.LOW or self._policy.approve_low
        patch = tool.apply(state, rows, op.columns, params)
        flags = tuple(dict.fromkeys(patch.flags))
        affected_rows = set(flags) | set(patch.remove_rows) | {row for row, _ in patch.cells}
        for _, values in patch.add_columns.values():
            affected_rows.update(values)
        if patch.remove_columns:
            affected_rows.update(state.frame.index)
        def display(value, column):
            if column in protected:
                return "[masked]"
            if value is None or isinstance(value, str) and not value:
                return "(empty)"
            if op.tool == "normalize_text" and isinstance(value, str) and value != value.strip():
                return "[masked text with surrounding whitespace]"
            return "[masked]"

        evidence = [{"row_id": row, "column_id": col,
                     "before": display(state.frame.at[row, col], col), "after": display(value, col)}
                    for (row, col), value in list(patch.cells.items())[:8]]
        evidence.extend({"row_id": row, "retained_row_id": keep, "before": "[masked]", "after": None}
                        for row, keep in list(patch.remove_rows.items())[:4])
        evidence.extend(patch.evidence[:10])
        trial = self._fork(state)
        error = None
        changed = False
        try:
            if patch.conflicts and op.tool == "merge_records":
                raise CleaningError("unresolved_merge_conflicts")
            if patch.cells or patch.headers or patch.add_columns or patch.remove_rows or patch.remove_columns or patch.order is not None:
                trial.apply(patch)
                changed = True
                actual = self._violations(trial)
                if not baseline:
                    baseline.append(self._violations(state))
                if actual - baseline[0]:
                    raise CleaningError("new_business_rule_violations")
        except CleaningError as exc:
            error = str(exc)
        except (ValueError, DecimalException):
            error = "post_validation_configuration_or_arithmetic_failure"
        # The caller advances to the trial only after it actually accepts the operation.
        if changed and error is None:
            trial._validated_violations = actual
        valid = ValidationResult(passed=error is None, code=error or "validated")
        # Include preceding operations and trusted reference context in approval replay checks.
        context = {name: Working(ref).revision() for name, ref in state.references.items()}
        if state.pseudonym_key:
            context["local_key_digest"] = sha256(state.pseudonym_key).hexdigest()
        token = _digest([run_id, op.id, state.revision(), context, require]) if require and valid.passed else None
        preview = Preview(operation_id=op.id, tool=op.tool, risk=risk, approval_required=require, token=token,
                          changed_cells=len(patch.cells) + sum(len(values) for _, values in patch.add_columns.values()),
                          affected_rows=len(affected_rows),
                          removed_rows=len(patch.remove_rows), removed_columns=len(patch.remove_columns),
                          conflicts=patch.conflicts, flags=flags, evidence=tuple(evidence), validation=valid)
        return preview, patch, trial, special_imputation

    @staticmethod
    def _failure(op, code):
        return Preview(operation_id=op.id, tool=op.tool, validation=ValidationResult(passed=False, code=code))

    def _try_prepare(self, state, op, run_id, baseline):
        try:
            return self._prepare(state, op, run_id, baseline)
        except CleaningError as exc:
            return self._failure(op, str(exc)), None, state, False
        except (ValidationError, ValueError, DecimalException, OverflowError):
            return self._failure(op, "invalid_parameters_or_input"), None, state, False

    def dry_run(self, plan: Plan) -> tuple[Preview, ...]:
        with self._lock:
            plan = plan.model_copy(deep=True)
            run, ordered = self._check(plan)
            state = self._working
            complete = set()
            previews = []
            baseline = []
            stopped = False
            for op in ordered:
                if stopped or not complete.issuperset(op.depends_on):
                    previews.append(self._failure(op, "dependency_or_plan_stopped"))
                    continue
                preview, _, after, _ = self._try_prepare(state, op, run, baseline)
                previews.append(preview)
                if preview.validation.passed:
                    complete.add(op.id)
                    state = after
                    if hasattr(after, "_validated_violations"):
                        baseline[:] = [after._validated_violations]
                elif plan.failure_policy == "stop":
                    stopped = True
            return tuple(previews)

    @staticmethod
    def _entries(state, op, patch: Patch, preview, approved, now):
        def entry(kind, before, after, row=None, col=None, retained=None):
            masked = ChangeRecord(
                operation_id=op.id, tool=op.tool, issue_ids=op.issue_ids, row_id=row, column_id=col,
                kind=kind, approved=approved, executed_at=now, validation=preview.validation,
                retained_row_id=retained, parameter_names=tuple(sorted(op.parameters)),
            )
            return LocalAudit(masked, before, after, op.reason, op.parameters)
        for (row, col), new in patch.cells.items():
            yield entry("cell", state.frame.at[row, col], new, row, col)
        for col, header in patch.headers.items():
            yield entry("header", state.headers[col], header, col=col)
        for col, (header, values) in patch.add_columns.items():
            yield entry("column_added", None, header, col=col)
            for row, value in values.items():
                yield entry("cell", None, value, row=row, col=col)
        for row, keep in patch.remove_rows.items():
            yield entry("row_removed", tuple(zip(state.frame.columns, state.frame.loc[row])), None, row, retained=keep)
        for col in sorted(patch.remove_columns):
            yield entry("column_removed", (state.headers[col], tuple(state.frame[col].items())), None, col=col)
        if patch.order is not None and patch.order != tuple(state.frame.columns):
            yield entry("column_order", tuple(state.frame.columns), patch.order)

    def execute(self, plan: Plan, approvals: tuple[Approval, ...] = (), *,
                deadline: float | None = None, on_operation_start: Callable[[str], None] | None = None) -> ExecutionResult:
        with self._lock:
            def check_deadline():
                if deadline is not None and perf_counter() >= deadline:
                    raise CleaningError("execution_deadline_exceeded")

            check_deadline()
            plan = plan.model_copy(deep=True)
            run_id, ordered = self._check(plan)
            approval_map = {item.operation_id: item for item in approvals}
            if len(approval_map) != len(approvals) or approval_map.keys() - {op.id for op in ordered}:
                raise CleaningError("invalid_approval_set")
            before = self._working
            baseline = []
            state = before
            successful, outcomes, raw_audit = set(), [], []
            stopped = False
            for op in ordered:
                check_deadline()
                if stopped or not successful.issuperset(op.depends_on):
                    preview = self._failure(op, "dependency_or_plan_stopped")
                    outcomes.append(OperationResult(preview=preview, status="skipped", code=preview.validation.code))
                    continue
                if on_operation_start is not None:
                    on_operation_start(op.id)
                preview, patch, after, special = self._try_prepare(state, op, run_id, baseline)
                approval = approval_map.get(op.id)
                approved = approval is not None and approval.token == preview.token
                if not preview.validation.passed:
                    status, code = "failure", preview.validation.code
                elif preview.approval_required and (not approved or special and not approval.allow_sensitive_or_identifier_imputation):
                    status, code = "approval_required", "operation_scope_approval_required"
                else:
                    raw_audit.extend(self._entries(state, op, patch, preview, approved, datetime.now(timezone.utc)))
                    state = after
                    if hasattr(after, "_validated_violations"):
                        baseline[:] = [after._validated_violations]
                    successful.add(op.id)
                    status, code = "success", "completed"
                outcomes.append(OperationResult(preview=preview, status=status, code=code))
                if status != "success" and plan.failure_policy == "stop":
                    stopped = True
            self._check_source()
            result_revision = state.revision()
            check_deadline()
            rollback = RollbackMetadata(run_id=run_id, original_revision=plan.revision,
                                        resulting_revision=result_revision, available=bool(raw_audit))
            if successful:
                self._runs.add(run_id)
                if raw_audit:
                    self._working = state
                    self._undo = (run_id, result_revision, before)
                    self._audit = tuple(raw_audit)
            return ExecutionResult(operations=tuple(outcomes), changes=tuple(item.change for item in raw_audit),
                                   rollback=rollback)

    def rollback(self, run_id: str, *, expected_original_revision: str | None = None) -> Dataset:
        """Restore the latest committed working snapshot. A consumed plan stays consumed."""
        with self._lock:
            if self._undo is None or self._undo[:2] != (run_id, self.revision):
                raise CleaningError("rollback_not_available_for_revision")
            if expected_original_revision is not None and self._undo[2].revision() != expected_original_revision:
                raise CleaningError("rollback_integrity_mismatch")
            self._working = self._undo[2]
            self._undo = None
            self._audit = ()
            return self.snapshot()
