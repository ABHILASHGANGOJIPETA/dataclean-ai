"""Durable lifecycle around the existing Agent and Stage 4 execution engine."""
from collections import Counter, defaultdict
from datetime import timedelta
from time import perf_counter
from uuid import uuid4

from pydantic import Field

from ..cleaning.models import Approval, Model
from ..cleaning.registry import REGISTRY
from ..storage.governance_models import (
    ApprovalRecord, Authority, DatasetRecord, Digest, ExecutionRecord, Explanation, MaskedChange,
    PlanRecord, PlanningRecord, ProfileRecord, QualityRecord, RejectedRecord, SnapshotRecord, SyncStatus,
    ValidationRecord, digest, now,
)
from ..storage.ledger import Ledger, LedgerError
from ..storage.rule_memory import RuleMemory, schema_signature
from .agent import Agent, REASONS
from .contracts import State
from .context import KNOWN_CATEGORIES


class Grant(Model):
    operation_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    challenge: Digest
    restricted_imputation_authorized: bool = False


def plan_record(plan, profile):
    # Equivalent operations share a diagnostic fingerprint, independent of authorization.
    effects = []
    issue_rows = {item.issue_id: set(item.affected_row_ids) for item in profile.issues}
    for op in plan.ordered():
        params = REGISTRY[op.tool].parameters.model_validate(op.parameters)
        scope = set(op.rows) if op.rows is not None else set().union(*(issue_rows.get(key, ()) for key in op.issue_ids))
        parameters = params.model_dump(mode="json", exclude={"basis", "context", "identity_basis", "business_basis"})
        effects.append([op.tool, list(op.columns), sorted(scope) if scope else None, parameters])
    return PlanRecord(fingerprint=digest(plan), effect_fingerprint=digest([plan.fingerprint, plan.revision, effects]),
                      dataset_fingerprint=plan.fingerprint, revision=plan.revision,
                      operations=tuple(op.id for op in plan.ordered()))


def _profile(report):
    categories = Counter(item.category if item.category in KNOWN_CATEGORIES else "other" for item in report.issues)
    columns = defaultdict(Counter)
    for item in report.issues:
        if item.column_id is not None:
            columns[item.column_id][item.category if item.category in KNOWN_CATEGORIES else "other"] += 1
    return ProfileRecord(categories=dict(categories), total=len(report.issues),
                         column_categories={key: dict(value) for key, value in columns.items()},
                         quality={key: value.score for key, value in report.quality.items()}, overall=report.overall_score)


def _provider(provider):
    return provider if provider in {"gemini", "groq", "mock", "manual"} else "other"


def _model(model):
    return model if model in {"gemini-3.1-flash-lite", "openai/gpt-oss-20b", "scripted-selection", "deterministic-local-rules"} else "other"


class GovernedRun:
    def __init__(self, ledger: Ledger, agent: Agent, *, snapshot_minutes=60):
        if not 1 <= snapshot_minutes <= 1440:
            raise ValueError("invalid_snapshot_retention")
        self.ledger = ledger
        self.agent = agent
        self.memory = RuleMemory(ledger)
        self.snapshot_minutes = snapshot_minutes
        self.snapshot = None
        self.retrieval = None
        self.retrieval_seconds = 0.0
        self._influence = {}
        self._plan = None
        self._challenge_nonce = uuid4().hex
        dataset = agent.dataset
        with ledger.transaction() as db:
            self.id = ledger.create_run(db, DatasetRecord(
                fingerprint=dataset.metadata.fingerprint, schema_signature=schema_signature(dataset),
                rows=dataset.metadata.rows, columns=dataset.metadata.columns, file_type=dataset.metadata.file_type,
                sheet_index=dataset.metadata.sheet_index,
            ))
            ledger.put_record(db, "profile", str(self.id), _profile(agent.profile), self.id)
            ledger.append(db, "profiling_completed", run_id=self.id, count=len(agent.profile.issues))
            ledger.put_record(db, "sync", str(self.id), SyncStatus(status="disabled", code="cloud_opt_in_required"), self.id)

    def _key(self, suffix):
        return f"{self.id.hex}-{suffix}"

    def _write_decisions(self, db, report):
        rationales = {value: key for key, value in REASONS.items()}
        for item in report.decisions:
            history = self._influence.get(item.proposal_id)
            data = Explanation(
                operation_id=item.proposal_id, issue_id=item.issue_id,
                category=item.category if item.category in KNOWN_CATEGORIES else "other",
                tool=item.tool if item.tool in REGISTRY else None, columns=item.column_ids,
                affected_records=item.affected_count, strategy=item.strategy, rationale_code=rationales.get(item.rationale, "unknown"),
                uncertainty=item.uncertainty, risk=item.risk,
                approval_required=item.approval_required, history=(history.rule.reference,) if history else (),
                provider=_provider(item.provider), model=_model(item.model), policy=item.policy,
                execution=item.execution, validation=item.post_validation,
                origin="deterministic" if item.provider in {"mock", "manual"} else "combined",
            )
            self.ledger.put_record(db, "explanation", self._key(item.proposal_id), data, self.id)

    def propose(self, recipes=(), *, context_signature=None, include_memory=None, authority: Authority | None = None):
        if authority is not None and authority.workspace != self.ledger.workspace:
            raise PermissionError("trusted_authorization_required")
        if include_memory is None:
            preferences = self.memory.preferences(authority.subject) if authority else {}
            include_memory = preferences.get("include_advisory_rules", True)
        with self.ledger.transaction() as db:
            self.ledger.transition(db, self.id, "planning", allowed={"registered"})
            self.ledger.append(db, "planning_started", run_id=self.id)
        started = perf_counter()
        self.retrieval = self.memory.retrieve(self.agent.dataset, self.agent.profile,
                                              context_signature=context_signature) if include_memory else None
        self.retrieval_seconds = perf_counter() - started
        explicit = {recipe.issue_id for recipe in recipes}
        eligible = [match for match in self.retrieval.matches if match.recipe.issue_id not in explicit] if self.retrieval else []
        report = self.agent.propose(tuple(recipes) + tuple(match.recipe for match in eligible))
        plan = self.agent.plan
        self._plan = plan_record(plan, self.agent.profile) if plan else None
        selected = set(self._plan.operations) if self._plan else set()
        self._influence = {item.recipe.id: item for item in eligible if item.recipe.id in selected}
        if self._influence:
            self.memory.mark_used(self._influence.values())
        with self.ledger.transaction() as db:
            self.ledger.put_record(db, "planning", str(self.id), PlanningRecord(
                status=report.state.value, rounds=report.rounds, requests=report.generation_requests,
                prompt_bytes=report.outbound_max_bytes, providers=tuple(_provider(a.provider) for a in report.attempts),
                valid_responses=sum(a.structured_valid for a in report.attempts),
            ), self.id)
            self._write_decisions(db, report)
            if report.decisions:
                self.ledger.append(db, "proposal_generated", run_id=self.id, count=len(report.decisions))
            if self._plan:
                self.ledger.put_record(db, "plan", str(self.id), self._plan, self.id)
                self.ledger.append(db, "preview_generated", run_id=self.id, count=len(selected))
                for request in report.requests:
                    self.ledger.append(db, "approval_requested", run_id=self.id, operation_id=request.operation_id,
                                       count=request.preview.affected_rows)
                state = "preview"
            else:
                if any(attempt.structured_valid and attempt.status != "accepted" for attempt in report.attempts):
                    self.ledger.append(db, "proposal_rejected_by_policy", run_id=self.id)
                state = "needs_review"
            self.ledger.transition(db, self.id, state, allowed={"planning"})
        return report

    def challenges(self):
        """Return new run-scoped approval challenges for the trusted review application."""
        return {item.operation_id: digest([str(self.id), self._challenge_nonce, item.preview.token])
                for item in self.agent.requests}

    def reject(self, authority: Authority, *, operation_id: str | None = None):
        authority.require(self.ledger.workspace, "execute")
        if self._plan is None:
            raise LedgerError("no_bound_plan")
        if operation_id is not None and operation_id not in self._plan.operations:
            raise LedgerError("unknown_operation")
        requested = self.challenges()
        if operation_id is not None:
            requested = {op: challenge for op, challenge in requested.items() if op == operation_id}
        with self.ledger.transaction() as db:
            self.ledger.transition(db, self.id, "rejected", allowed={"preview"})
            for op, challenge in requested.items():
                self._approval(db, op, challenge, authority, decision="rejected")
            self.ledger.put_record(db, "rejected", str(self.id), RejectedRecord(
                plan_fingerprint=self._plan.fingerprint, principal=authority.subject,
                operation_ids=(operation_id,) if operation_id else self._plan.operations,
            ), self.id)
            self.ledger.append(db, "approval_rejected", run_id=self.id, subject=authority.subject,
                               operation_id=operation_id)
        report = self.agent.reject()
        with self.ledger.transaction() as db:
            self._write_decisions(db, report)
        return report

    def _approval(self, db, op, challenge, authority, *, decision, restricted=False):
        self.ledger.put_record(db, "approval", self._key(op), ApprovalRecord(
            plan_fingerprint=self._plan.fingerprint, dataset_fingerprint=self._plan.dataset_fingerprint,
            revision=self._plan.revision, operation_id=op, principal=authority.subject, decision=decision,
            token_digest=digest(challenge), restricted_imputation_authorized=restricted,
        ), self.id)

    def execute(self, authority: Authority, grants: tuple[Grant, ...] = (), *,
                approvers: dict[str, Authority] | None = None):
        authority.require(self.ledger.workspace, "execute")
        if self._plan is None or self.agent.plan is None or plan_record(self.agent.plan, self.agent.profile) != self._plan:
            raise LedgerError("no_bound_plan")
        expected = self.challenges()
        supplied = {grant.operation_id: grant.challenge for grant in grants}
        if supplied != expected or len(grants) != len(supplied):
            raise LedgerError("fresh_approval_required")
        approvers = {operation: authority for operation in expected} if approvers is None else approvers
        if approvers.keys() != expected.keys():
            raise LedgerError("fresh_approval_required")
        for approver in approvers.values():
            approver.require(self.ledger.workspace, "execute")
        restricted = {grant.operation_id: grant.restricted_imputation_authorized for grant in grants}
        with self.ledger.transaction() as db:
            for match in self._influence.values():
                rule = self.memory._load(db, match.rule.rule_id, match.rule.version)
                if rule.state != "approved" or rule.spec.expires_at and rule.spec.expires_at <= now():
                    raise LedgerError("rule_no_longer_available")
            self.ledger.claim(db, self.id, self._plan.fingerprint)
            for op, challenge in expected.items():
                self._approval(db, op, challenge, approvers[op], decision="granted", restricted=restricted[op])
                self.ledger.append(db, "approval_granted", run_id=self.id, operation_id=op, subject=approvers[op].subject)
            self.ledger.append(db, "execution_started", run_id=self.id, subject=authority.subject)

        def operation_started(operation_id):
            with self.ledger.transaction() as db:
                self.ledger.append(db, "operation_dispatched", run_id=self.id, operation_id=operation_id)

        result = self.agent.execute(tuple(
            Approval(operation_id=request.operation_id, token=request.preview.token,
                     allow_sensitive_or_identifier_imputation=restricted[request.operation_id])
            for request in self.agent.requests
        ), on_operation_start=operation_started)
        self._finish(result)
        return result

    def record_execution_failure(self, code):
        with self.ledger.transaction() as db:
            changed = db.execute(
                """UPDATE gov_runs SET state='failed',updated=?
                   WHERE workspace=? AND id=? AND state IN ('preview','executing','completed','needs_review')""",
                (now().isoformat(), self.ledger.workspace, str(self.id)),
            )
            if changed.rowcount:
                self.ledger.append(db, "execution_failed", run_id=self.id, code=code)

    def _finish(self, report):
        execution = report.execution
        comparison = report.comparison
        state = "completed" if report.state == State.COMPLETED else "failed" if report.state == State.FAILED else "needs_review"
        with self.ledger.transaction() as db:
            self._write_decisions(db, report)
            if execution:
                for item in execution.operations:
                    self.ledger.append(db, "operation_completed" if item.status == "success" else "operation_failed",
                                       run_id=self.id, operation_id=item.preview.operation_id, code=item.status)
                for index, change in enumerate(execution.changes, 1):
                    self.ledger.put_record(db, "change", self._key(f"change-{index:09}"), MaskedChange(
                        operation_id=change.operation_id, issues=change.issue_ids, row_id=change.row_id,
                        column_id=change.column_id, kind=change.kind, retained_row=change.retained_row_id,
                        validation_passed=change.validation.passed,
                    ), self.id)
                self.ledger.put_record(db, "execution", str(self.id), ExecutionRecord(
                    statuses={item.preview.operation_id: item.status for item in execution.operations},
                    changed_cells=sum(item.kind == "cell" for item in execution.changes),
                    removed_rows=sum(item.kind == "row_removed" for item in execution.changes),
                    seconds=report.execution_seconds or 0, resulting_revision=execution.rollback.resulting_revision,
                ), self.id)
                if execution.rollback.available:
                    snap = execution.rollback
                    self.snapshot = SnapshotRecord(snapshot_id=uuid4(), revision=snap.original_revision,
                                                   integrity_hash=snap.original_revision, availability="session_only",
                                                   expires_at=now() + timedelta(minutes=self.snapshot_minutes))
                    self.ledger.put_record(db, "snapshot", str(self.id), self.snapshot, self.id)
            if comparison:
                self.ledger.put_record(db, "quality", str(self.id), QualityRecord(
                    before=comparison.quality_before, after=comparison.quality_after,
                    overall_before=comparison.overall_before, overall_after=comparison.overall_after,
                    overall_after_all_columns=comparison.overall_after_all_columns,
                    quality_excludes_new_features=comparison.quality_excludes_new_features,
                ), self.id)
            self.ledger.put_record(db, "validation", str(self.id), ValidationRecord(
                status="complete" if comparison and state == "completed" else "needs_review" if execution else "unavailable",
                resolved=len(comparison.resolved) if comparison else 0,
                remaining=len(comparison.remaining) if comparison else 0,
                introduced=len(comparison.introduced) if comparison else 0,
                source_preserved=report.source_preserved,
            ), self.id)
            self.ledger.append(db, "validation_completed", run_id=self.id, code=state)
            self.ledger.transition(db, self.id, state, allowed={"executing"})

    def rollback(self, authority: Authority):
        authority.require(self.ledger.workspace, "restore")
        if self.snapshot is None or self.snapshot.availability != "session_only" or self.snapshot.expires_at <= now():
            raise LedgerError("rollback_snapshot_unavailable")
        result = self.agent.engine.rollback(self.agent.execution.rollback.run_id,
                                            expected_original_revision=self.snapshot.integrity_hash)
        if self.agent.engine.revision != self.snapshot.integrity_hash:
            raise LedgerError("rollback_integrity_mismatch")
        self.snapshot = self.snapshot.model_copy(update={"availability": "restored"})
        with self.ledger.transaction() as db:
            self.ledger.put_record(db, "snapshot", str(self.id), self.snapshot, self.id)
            self.ledger.transition(db, self.id, "rolled_back", allowed={"completed", "needs_review", "failed"})
            self.ledger.append(db, "rollback_performed", run_id=self.id, subject=authority.subject)
        return result

    def record_export(self):
        with self.ledger.transaction() as db:
            row = db.execute("SELECT state FROM gov_runs WHERE workspace=? AND id=?",
                             (self.ledger.workspace, str(self.id))).fetchone()
            if row is None or row["state"] != "completed":
                raise LedgerError("run_not_exportable")
            self.ledger.append(db, "export_generated", run_id=self.id, key=self._key("export"))
