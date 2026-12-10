"""Bounded proposal, approval and cleaning orchestration."""
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path
from time import perf_counter, sleep
from typing import Protocol

from ..cleaning.engine import CleaningEngine
from ..cleaning.models import Approval, ExecutionResult, Model, Plan, Preview
from ..cleaning.registry import REGISTRY
from ..cleaning.state import CleaningError
from ..ingestion.loader import Dataset
from ..profiling.configuration import ProfilingConfig
from ..reporting.cleaning_report import Comparison, reprofile
from ..reporting.profile_report import ProfileReport
from .context import PolicyError, build_candidates, outbound_prompt
from .contracts import Choices, Decision, Limits, Recipe, Request, State, parse_choices
from .llm import FailureReason, ProviderError, StructuredReply
from .memory import AgentMemory, InMemoryAgentMemory, MemoryEntry


class PlannerProvider(Protocol):
    name: str
    model: str

    def generate_structured(self, prompt: str, schema: dict, *, max_tokens: int) -> StructuredReply: ...


class Attempt(Model):
    provider: str
    model: str
    status: str
    structured_valid: bool = False
    http_status: int | None = None
    seconds: float
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    total_tokens: int | None = None


class AgentReport(Model):
    state: State
    code: str
    transitions: tuple[State, ...]
    rounds: int
    generation_requests: int
    outbound_max_bytes: int
    planning_seconds: float
    execution_seconds: float | None
    evaluation_seconds: float | None
    decisions: tuple[Decision, ...]
    requests: tuple[Request, ...]
    previews: tuple[Preview, ...] = ()
    attempts: tuple[Attempt, ...]
    execution: ExecutionResult | None
    comparison: Comparison | None
    source_preserved: bool | None
    objective: str
    follow_up: str


REASONS = {
    "observed_format": "The profiling signal identifies a format difference worth reviewing.",
    "duplicate_evidence": "The profiling finding identifies records for duplicate review.",
    "trusted_context": "The candidate has explicitly configured local business context.",
    "uncertain_match": "The observed similarity leaves uncertainty about equivalence.",
    "insufficient_context": "The observation needs additional policy or authoritative context.",
    "potentially_legitimate": "The pattern may be valid for this dataset.",
    "unsupported": "The registry has no applicable candidate for this finding.",
}


class Agent:
    """Keep all executable parameters and approval decisions in trusted local code."""

    def __init__(self, dataset: Dataset, profile: ProfileReport, primary: PlannerProvider | None,
                 backup: PlannerProvider | None = None, *, config: ProfilingConfig | None = None,
                 references: dict[str, Dataset] | None = None, source_path: Path | None = None,
                 limits: Limits | None = None, memory: AgentMemory | None = None,
                 pseudonym_key: bytes | None = None, local_fallback=None, progress=None):
        self.providers = (primary, backup) + ((local_fallback,) if local_fallback else ())
        self.local_fallback = local_fallback
        self.progress = progress or (lambda phase: None)
        self.config = config.model_copy(deep=True) if config else ProfilingConfig()
        self.references = references or {}
        self.source_path = source_path
        self.limits = limits or Limits()
        self.memory = memory if memory is not None else InMemoryAgentMemory()
        self.engine = CleaningEngine(dataset, profile, source_path=source_path, guard=self.config,
                                     references=self.references, pseudonym_key=pseudonym_key)
        self._pseudonym_key = pseudonym_key
        self.profile = profile.model_copy(deep=True)
        self.dataset = dataset
        self.state = State.OBSERVING
        self.transitions = [self.state]
        self.code = "ready"
        self.rounds = self.call_count = self.outbound_max_bytes = 0
        self.planning_seconds = 0.0
        self.execution_seconds = self.evaluation_seconds = None
        self.attempts: list[Attempt] = []
        self.decisions = ()
        self.requests: tuple[Request, ...] = ()
        self.previews: tuple[Preview, ...] = ()
        self._plan: Plan | None = None
        self.execution = self.comparison = None
        self.source_preserved = None
        self._sent = set()
        self.candidates = ()
        self.preview_rejections = {}

    def _state(self, value, code):
        self.state, self.code = value, code
        self.transitions.append(value)

    @property
    def plan(self) -> Plan | None:
        # This contains local values and is deliberately separate from the report.
        return self._plan.model_copy(deep=True) if self._plan else None

    def report(self) -> AgentReport:
        objective = "awaiting_evaluation"
        follow_up = "none"
        if self.comparison:
            out = self.comparison
            objective = ("review_new_findings" if out.introduced else
                         "findings_resolved" if out.resolved else "no_findings_resolved")
            follow_up = ("request_further_review" if out.introduced else
                         "optional_bounded_follow_up" if out.remaining and out.resolved and self.rounds < self.limits.rounds
                         and self.call_count < self.limits.calls else "none")
        return AgentReport(state=self.state, code=self.code, transitions=tuple(self.transitions), rounds=self.rounds,
                           generation_requests=self.call_count, outbound_max_bytes=self.outbound_max_bytes,
                           planning_seconds=round(self.planning_seconds, 6), execution_seconds=self.execution_seconds,
                           evaluation_seconds=self.evaluation_seconds, decisions=self.decisions, requests=self.requests,
                           previews=self.previews, attempts=tuple(self.attempts), execution=self.execution, comparison=self.comparison,
                           source_preserved=self.source_preserved, objective=objective, follow_up=follow_up)

    def _validate(self, selection, candidates, provider):
        by_number = {item.number: item for item in candidates}
        chosen = set()
        operations, details = [], []
        for item in selection.decisions:
            candidate = by_number.get(item.candidate)
            if candidate is None or item.candidate in chosen:
                raise PolicyError("invalid_candidate_reference")
            chosen.add(item.candidate)
            op = candidate.operation
            if item.decision == "recommend":
                if op is None or item.uncertainty == "high":
                    raise PolicyError("unsupported_or_uncertain_operation")
                if item.rationale == "trusted_context" and not candidate.local_context:
                    raise PolicyError("unconfirmed_business_context")
                operations.append(op)
            details.append((item, candidate))
        if len(operations) > self.limits.operations:
            raise PolicyError("operation_limit")
        plan = previews = None
        if operations:
            plan = Plan(fingerprint=self.dataset.metadata.fingerprint, revision=self.engine.revision,
                        operations=tuple(operations))
            try:
                plan.ordered()
                self.progress("generating_dry_run")
                previews = {item.operation_id: item for item in self.engine.dry_run(plan)}
            except (ValueError, CleaningError):
                raise PolicyError("dependency_or_source_validation_failed") from None
            if any(not item.validation.passed for item in previews.values()):
                self.preview_rejections.update({
                    operation.issue_ids[0]: previews[operation.id].validation.code
                    for operation in operations if not previews[operation.id].validation.passed
                })
                raise PolicyError("stage4_preview_rejected")
            if sum(item.affected_rows for item in previews.values()) > self.limits.affected_records:
                raise PolicyError("affected_record_limit")
        decisions, requests = [], []
        for item, candidate in details:
            op = candidate.operation
            tool = REGISTRY[op.tool] if op else None
            preview = previews.get(op.id) if previews and op else None
            reason = REASONS[item.rationale]
            alternative = ("retain_current_values", "request_authoritative_context")
            validation = tool.post_validation if tool else "Review evidence and business context locally."
            benefit = tool.expected_output if tool else "Avoid an unsupported or unwanted modification."
            context = (tool.preconditions if tool and preview and preview.approval_required else
                       "confirmed_locally" if candidate.local_context else
                       "additional_context_needed" if item.decision in {"request_context", "review", "defer"} else "none")
            decisions.append(Decision(
                proposal_id=op.id if preview else f"review-{candidate.number}", fingerprint=self.dataset.metadata.fingerprint,
                issue_id=candidate.issue_id, category=candidate.category, tool=op.tool if preview else None,
                column_ids=op.columns if preview else (),
                affected_count=preview.affected_rows if preview else candidate.count, strategy=item.decision,
                rationale=reason, uncertainty=item.uncertainty, alternatives=alternative, expected_benefit=benefit,
                context_required=context, validation=validation, policy="stage4_preview_passed" if preview else "review_only",
                risk=preview.risk if preview else None, approval_required=preview.approval_required if preview else False,
                provider=provider.name, model=provider.model,
            ))
            if preview and preview.approval_required:
                # Preview risk is derived by the execution engine.
                requests.append(Request(operation_id=op.id, risk=preview.risk, approval_required=True,
                                        preview=preview, rationale=reason, expected_impact=benefit,
                                        alternatives=alternative, validation=validation))
        return plan, tuple(decisions), tuple(requests), tuple(previews.values()) if previews else ()

    def propose(self, recipes: tuple[Recipe, ...] = ()) -> AgentReport:
        started = perf_counter()
        try:
            self._propose(recipes)
        finally:
            self.planning_seconds += perf_counter() - started
        return self.report()

    def _propose(self, recipes):
        if self.state not in {State.OBSERVING, State.NEEDS_REVIEW, State.COMPLETED, State.UNAVAILABLE}:
            raise PolicyError("proposal_not_allowed_in_state")
        if self.comparison and self.report().follow_up != "optional_bounded_follow_up":
            self.code = "no_safe_follow_up"
            return self.report()
        if self.rounds >= self.limits.rounds or self.call_count >= self.limits.calls:
            self._state(State.NEEDS_REVIEW, "planning_budget_exhausted")
            return self.report()
        if all(provider is None for provider in self.providers):
            self._state(State.UNAVAILABLE, "no_provider_configured_or_available")
            return self.report()
        try:
            self.progress("analyzing_issues")
            self.preview_rejections = {}
            candidates = self.candidates = build_candidates(
                self.profile, self.limits, recipes,
                dataset=self.dataset if getattr(self.local_fallback, "enhanced", False) else None,
            )
            if not candidates:
                self._state(State.NEEDS_REVIEW, "no_eligible_findings")
                return self.report()
            self.progress("preparing_context")
            prompt = outbound_prompt(self.profile, candidates, self.config, len(self.references), self.limits)
            key = sha256((prompt + repr([item.operation.model_dump_json() for item in candidates
                                        if item.operation])).encode()).hexdigest()
            if key in self._sent:
                self._state(State.NEEDS_REVIEW, "duplicate_request_prevented")
                return self.report()
            self._sent.add(key)
            self.outbound_max_bytes = max(self.outbound_max_bytes, len(prompt.encode()))
            self.rounds += 1
            if self.comparison:
                self.engine = CleaningEngine(self.dataset, self.profile, source_path=self.source_path,
                                             guard=self.config, references=self.references,
                                             pseudonym_key=self._pseudonym_key)
            self._plan = None
            self.decisions = self.requests = ()
            self.previews = ()
            self.comparison = self.execution = None
            had_response = False
            for provider in self.providers:
                if provider is None:
                    continue
                for retry in range(self.limits.retries + 1):
                    if self.call_count >= self.limits.calls and provider is not self.local_fallback:
                        break
                    self._state(State.PLANNING, "requesting_structured_choices")
                    self.progress("selecting_strategies")
                    if provider is not self.local_fallback:
                        self.call_count += 1
                    request_started = perf_counter()
                    reply = None
                    valid = False
                    http_status = None
                    try:
                        reply = provider.generate_structured(prompt, Choices.model_json_schema(),
                                                             max_tokens=self.limits.response_tokens)
                        had_response = True
                        self._state(State.VALIDATING, "validating_choices")
                        self.progress("validating_recommendations")
                        selections = parse_choices(reply.text)
                        valid = True
                        plan, decisions, requests, previews = self._validate(selections, candidates, provider)
                        outcome = "accepted"
                    except ProviderError as exc:
                        outcome = exc.reason.value
                        http_status = exc.http_status
                    except PolicyError as exc:
                        outcome = str(exc)
                    except (ValueError, RecursionError):
                        outcome = "invalid_structured_response"
                    self.attempts.append(Attempt(
                        provider=provider.name, model=provider.model, status=outcome, structured_valid=valid,
                        http_status=http_status,
                        seconds=round(perf_counter() - request_started, 6),
                        input_tokens=reply.input_tokens if reply else None, output_tokens=reply.output_tokens if reply else None,
                        reasoning_tokens=reply.reasoning_tokens if reply else None, total_tokens=reply.total_tokens if reply else None,
                    ))
                    if outcome == "accepted":
                        self._plan, self.decisions, self.requests = plan, decisions, requests
                        self.previews = previews
                        for decision in decisions:
                            self.memory.record(MemoryEntry("proposal", decision.proposal_id, decision.policy))
                        if plan:
                            self._state(State.PREVIEW_READY, "validated_preview")
                            if requests:
                                self._state(State.AWAITING_APPROVAL, "explicit_approval_required")
                        else:
                            self._state(State.NEEDS_REVIEW, "review_only_or_no_action")
                        return self.report()
                    if outcome != FailureReason.SERVICE or retry >= self.limits.retries or self.call_count >= self.limits.calls:
                        break
                    sleep(0.15)
            self._state(State.NEEDS_REVIEW if had_response else State.UNAVAILABLE,
                        "no_valid_proposal" if had_response else "no_provider_response")
            return self.report()
        except PolicyError as exc:
            self._state(State.NEEDS_REVIEW, str(exc))
            return self.report()

    def reject(self) -> AgentReport:
        if self.state not in {State.AWAITING_APPROVAL, State.PREVIEW_READY}:
            raise PolicyError("no_pending_proposal")
        for request in self.requests:
            self.memory.record(MemoryEntry("review", request.operation_id, "rejected"))
        self.decisions = tuple(d.model_copy(update={"execution": "rejected"}) if d.tool else d for d in self.decisions)
        self._plan = None
        self.requests = ()
        self._state(State.NEEDS_REVIEW, "proposal_rejected")
        return self.report()

    def execute(self, approvals: tuple[Approval, ...] = (), *,
                on_operation_start: Callable[[str], None] | None = None) -> AgentReport:
        if self.state not in {State.AWAITING_APPROVAL, State.PREVIEW_READY} or not self._plan:
            raise PolicyError("no_executable_plan")
        supplied = {item.operation_id: item.token for item in approvals}
        expected = {item.operation_id: item.preview.token for item in self.requests}
        if supplied != expected or len(approvals) != len(supplied):
            self._state(State.AWAITING_APPROVAL, "approval_missing_or_mismatched")
            return self.report()
        self._state(State.EXECUTING, "authorized_stage4_execution")
        self.progress("executing_operations")
        started = perf_counter()
        try:
            self.execution = self.engine.execute(self._plan, approvals, deadline=started + self.limits.execute_seconds,
                                                 on_operation_start=on_operation_start)
        except CleaningError as exc:
            self.execution_seconds = round(perf_counter() - started, 6)
            self._state(State.FAILED, str(exc))
            return self.report()
        self.execution_seconds = round(perf_counter() - started, 6)
        self.progress("validating_corrections")
        self.source_preserved = True if self.source_path is not None else None
        results = {item.preview.operation_id: item for item in self.execution.operations}
        self.decisions = tuple(d.model_copy(update={
            "execution": results[d.proposal_id].status,
            "post_validation": results[d.proposal_id].preview.validation.code,
        }) if d.proposal_id in results else d for d in self.decisions)
        for key, result in results.items():
            self.memory.record(MemoryEntry("execution", key, result.status))
        self._state(State.EVALUATING, "reprofiling_working_copy")
        self.progress("reprofiling")
        started = perf_counter()
        try:
            working = self.engine.snapshot()
            after, self.comparison = reprofile(self.profile, working, self.config, references=self.references)
            self.profile = after
            self.dataset = working
        except (ValueError, ArithmeticError):
            self._state(State.FAILED, "post_cleaning_evaluation_failed")
        else:
            succeeded = all(item.status == "success" for item in results.values())
            self._state(State.COMPLETED if succeeded else State.NEEDS_REVIEW,
                        "evaluation_complete" if succeeded else "operation_failed_or_skipped")
        self.evaluation_seconds = round(perf_counter() - started, 6)
        return self.report()
