"""Local Stage 5 agent CLI and synthetic evaluation."""
import argparse
import csv
import json
import logging

from pydantic import TypeAdapter

from ..cleaning.cli import _json, _path, _read
from ..cleaning.models import Approval
from ..config import load_settings
from ..ingestion.loader import load_dataset
from ..profiling.configuration import ProfilingConfig
from ..profiling.demo import SIZES
from ..profiling.engine import profile_dataset
from ..reporting.cleaning_report import export_dataset
from ..reporting.profile_report import ProfileReport
from .agent import Agent
from .contracts import Limits, Recipe, State
from .gemini import GeminiProvider
from .groq_provider import GroqProvider
from .llm import FailureReason, ProviderError, StructuredReply


class ScriptedProvider:
    """An explicit mock that chooses a fixed set of labeled synthetic scenarios."""
    name = "mock"
    model = "scripted-selection"

    def __init__(self, labeled_only=False):
        self.labeled_only = labeled_only

    def generate_structured(self, prompt, schema, *, max_tokens):
        context = json.loads(prompt.split("\n", 1)[1])
        choices = []
        for entry in context["candidates"]:
            if entry["tool"] and (not self.labeled_only or entry["context_confirmed_locally"]):
                rationale = ("trusted_context" if entry["context_confirmed_locally"] else
                             "duplicate_evidence" if entry["tool"] == "resolve_duplicates" else "observed_format")
                choices.append({"candidate": entry["candidate"], "decision": "recommend",
                                "rationale": rationale, "uncertainty": "low"})
        return StructuredReply(json.dumps({"decisions": choices[:context["max_operations"]]}))


def _available(only=None):
    settings = load_settings()
    configured = (
        ("gemini", GeminiProvider(settings.gemini_key, settings.timeout_seconds) if settings.gemini_key else None),
        ("groq", GroqProvider(settings.groq_key, settings.timeout_seconds) if settings.groq_key else None),
    )
    providers, checks = [], []
    for name, provider in configured:
        if only is not None and name != only:
            continue
        status, requests = FailureReason.NOT_CONFIGURED.value, 0
        if provider:
            requests = 1
            try:
                status = "available" if provider.verify_model() else FailureReason.MODEL.value
            except ProviderError as exc:
                status = exc.reason.value
        providers.append(provider if status == "available" else None)
        checks.append({"provider": name, "model": provider.model if provider else None, "status": status,
                       "catalog_requests": requests})
    return tuple(providers), checks


def _synthetic_recipes(dataset, report):
    scenarios = (
        ("category-case", "category_representation", "c4", (10,), "map_categories", {"mappings": {"active": "Active"}}),
        ("category-spelling", "category_spelling_candidate", "c4", (11,), "map_categories", {"mappings": {"Actve": "Active"}}),
        ("restore-total", "rule_product", "c9", (13,), "reconcile_business_values",
         {"method": "multiply", "operands": ["c7", "c8"], "basis": "Synthetic quantity and unit price are authoritative."}),
        ("reference-status", "rule_accuracy", "c4", (27,), "reconcile_business_values",
         {"method": "reference", "reference": "verified", "reference_key": "lookup_id", "reference_value": "verified_status",
          "lookup_column": "c1", "basis": "Synthetic status reference is authoritative."}),
        ("duplicate", "exact_duplicate", None, (20, 23), "resolve_duplicates", {"comparison": "exact"}),
        ("empty", "empty_row", None, (26,), "remove_empty_rows", {}),
    )
    recipes = []
    for key, category, column, positions, tool, parameters in scenarios:
        rows = tuple(dataset.row_ids[position - 1] for position in positions)
        issue = next(i for i in report.issues if i.category == category and i.column_id == column
                     and set(rows) <= set(i.affected_row_ids))
        recipes.append(Recipe(id=key, issue_id=issue.issue_id, tool=tool, columns=(column,) if column else (),
                              rows=rows, parameters=parameters))
    return tuple(recipes)


def _offline(inputs, output):
    output.mkdir(parents=True, exist_ok=False)
    summaries = []
    for name in SIZES:
        directory = output / name
        directory.mkdir()
        source = inputs / f"{name}.csv"
        dataset = load_dataset(source)
        findings = ProfileReport.model_validate_json(_read(inputs / f"{name}_profile.json"))
        config = ProfilingConfig.model_validate_json(_read(inputs / f"{name}_config.json", 1024 * 1024))
        references = {"verified": load_dataset(inputs / f"{name}_reference.csv")}
        recipes = _synthetic_recipes(dataset, findings)
        agent = Agent(dataset, findings, ScriptedProvider(labeled_only=True), config=config,
                      references=references, source_path=source)
        preview = agent.propose(recipes)
        if preview.state != State.AWAITING_APPROVAL:
            raise ValueError("synthetic_preview_failed")
        _json(directory / "mock_preview.json", preview.model_dump(mode="json"))
        plan = agent.plan
        _json(directory / "mock_selected_plan.json", plan.model_dump(mode="json"))
        # These approvals belong to this labeled fixture only.
        result = agent.execute(tuple(Approval(operation_id=req.operation_id, token=req.preview.token)
                                     for req in preview.requests))
        _json(directory / "mock_agent_report.json", result.model_dump(mode="json"))
        comparison = result.comparison
        if result.state != State.COMPLETED or comparison is None:
            raise ValueError("synthetic_execution_failed")
        expected = {(recipe.id, recipe.tool) for recipe in recipes}
        selected = {(op.id, op.tool) for op in plan.operations}
        summary = {
            "source": "mock", "dataset": name, "rows": dataset.metadata.rows,
            "selected_tools_correct": len(expected & selected), "labeled_tools": len(expected),
            "operations_executed": sum(item.status == "success" for item in result.execution.operations),
            "approval_requests": len(preview.requests), "external_requests": 0,
            "mock_requests": result.generation_requests, "outbound_bytes": result.outbound_max_bytes,
            "planning_seconds": result.planning_seconds, "execution_seconds": result.execution_seconds,
            "evaluation_seconds": result.evaluation_seconds, "resolved": len(comparison.resolved),
            "remaining": len(comparison.remaining), "introduced": len(comparison.introduced),
            "quality_before": comparison.quality_before, "quality_after": comparison.quality_after,
            "overall_before": comparison.overall_before, "overall_after": comparison.overall_after,
            "source_preserved": result.source_preserved,
        }
        summaries.append(summary)
        print(json.dumps(summary), flush=True)
    _json(output / "mock_summary.json", summaries)


def _live_smoke(output, only=None):
    output.mkdir(parents=True, exist_ok=False)
    source = output / "synthetic_status.csv"
    with source.open("x", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows([["status", "region"], [" Active ", "A"], ["Pending", "B"],
                                     ["Pending", "B"], ["Closed", "C"]])
    dataset = load_dataset(source)
    report = profile_dataset(dataset)
    providers, checks = _available(only)
    summaries = []
    for provider, check in zip(providers, checks):
        agent = Agent(dataset, report, provider, source_path=source, limits=Limits(calls=1, rounds=1, retries=0))
        result = agent.propose()
        name = check["provider"]
        _json(output / f"{name}_decision_report.json", result.model_dump(mode="json"))
        if agent.plan:
            _json(output / f"{name}_proposed_plan.json", agent.plan.model_dump(mode="json"))
        expected = set()
        if agent.plan:
            expected = {(decision.category, decision.tool) for decision in result.decisions if decision.tool}
        labels = {("outer_whitespace", "normalize_text"), ("exact_duplicate", "resolve_duplicates")}
        summary = {**check, "state": result.state, "generation_requests": result.generation_requests,
                   "outbound_bytes": result.outbound_max_bytes, "planning_seconds": result.planning_seconds,
                   "correct_selected": len(expected & labels), "selected": len(expected), "labeled_options": len(labels),
                   "attempts": [attempt.model_dump(mode="json") for attempt in result.attempts],
                   "validated_plan": agent.plan is not None}
        summaries.append(summary)
        print(json.dumps(summary), flush=True)
    _json(output / "live_summary.json", summaries)
    return 0 if all(item["validated_plan"] for item in summaries) else 1


def _references(values):
    result = {}
    for item in values:
        key, sep, value = item.partition("=")
        if not key or not sep or not value or key in result:
            raise ValueError("invalid_reference")
        result[key] = load_dataset(_path(value))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    offline = commands.add_parser("mock-demo")
    offline.add_argument("--inputs", default="data/stage3-verified")
    offline.add_argument("--output", required=True)
    live = commands.add_parser("live-smoke")
    live.add_argument("--output", required=True)
    live.add_argument("--provider", choices=("gemini", "groq"))
    live.add_argument("--authorize-free-tier-live", action="store_true")
    run = commands.add_parser("run")
    run.add_argument("source")
    run.add_argument("--sheet-index", type=int, default=0)
    run.add_argument("--delimiter", choices=(",", ";", "\t", "|"))
    run.add_argument("--mode", choices=("mock", "live"), required=True)
    run.add_argument("--authorize-free-tier-live", action="store_true")
    run.add_argument("--execute", action="store_true")
    run.add_argument("--output", required=True)
    run.add_argument("--config")
    run.add_argument("--reference", action="append", default=[])
    run.add_argument("--recipes")
    args = parser.parse_args()
    live_requested = args.command == "live-smoke" or (args.command == "run" and args.mode == "live")
    if live_requested and not args.authorize_free_tier_live:
        parser.error("Live use requires explicit free-tier and sanitized-context authorization.")
    logging.disable(logging.CRITICAL)
    try:
        if args.command == "mock-demo":
            _offline(_path(args.inputs), _path(args.output))
            return 0
        if args.command == "live-smoke":
            return _live_smoke(_path(args.output), args.provider)
        path = _path(args.source)
        dataset = load_dataset(path, sheet=args.sheet_index, delimiter=args.delimiter)
        config = ProfilingConfig.model_validate_json(_read(_path(args.config), 1024 * 1024)) if args.config else ProfilingConfig()
        references = _references(args.reference)
        findings = profile_dataset(dataset, config, references=references)
        recipes = TypeAdapter(tuple[Recipe, ...]).validate_json(_read(_path(args.recipes), 1024 * 1024)) if args.recipes else ()
        directory = _path(args.output)
        directory.mkdir(parents=True, exist_ok=False)
        providers, checks = _available() if live_requested else ((ScriptedProvider(), None), [])
        agent = Agent(dataset, findings, *providers, config=config, references=references, source_path=path)
        report = agent.propose(recipes)
        _json(directory / "preview.json", report.model_dump(mode="json"))
        if agent.plan is not None:
            _json(directory / "proposed_plan.json", agent.plan.model_dump(mode="json"))
        if args.execute and report.state == State.AWAITING_APPROVAL:
            print(json.dumps([req.model_dump(mode="json") for req in report.requests], ensure_ascii=True))
            try:
                consent = input("Type APPROVE PLAN to approve these exact operations: ")
            except EOFError:
                consent = ""
            if consent == "APPROVE PLAN":
                report = agent.execute(tuple(Approval(operation_id=req.operation_id, token=req.preview.token)
                                             for req in report.requests))
            else:
                report = agent.reject()
        elif args.execute and report.state == State.PREVIEW_READY:
            report = agent.execute()
        if report.state == State.COMPLETED:
            export_dataset(agent.engine.snapshot(), directory / "cleaned.csv")
            export_dataset(agent.engine.snapshot(), directory / "cleaned.xlsx")
        _json(directory / "agent_report.json", report.model_dump(mode="json"))
        _json(directory / "provider_checks.json", checks)
        print(f"{report.state.value}: {report.code}")
        return 0 if report.state in {State.COMPLETED, State.AWAITING_APPROVAL, State.PREVIEW_READY} else 1
    except (ValueError, OSError, StopIteration):
        parser.exit(1, "Agent command failed. Check paths, inputs, and trusted configuration.\n")


if __name__ == "__main__":
    raise SystemExit(main())
