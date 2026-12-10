"""Local Stage 4 CLI for previewing and executing reviewed cleaning plans."""
import argparse
from decimal import Decimal
from hashlib import file_digest
import json
from pathlib import Path
from time import perf_counter

from pydantic import TypeAdapter

from ..config import PROJECT_ROOT
from ..ingestion.loader import load_dataset
from ..profiling.configuration import ProfilingConfig
from ..profiling.demo import SIZES
from ..reporting.cleaning_report import export_dataset, export_result, reprofile
from ..reporting.profile_report import ProfileReport
from .engine import CleaningEngine
from .models import Approval, Operation, Plan
from .registry import REGISTRY, recommend_tools
from .state import CleaningError


def _path(value):
    target = Path(value).resolve()
    if not target.is_relative_to(PROJECT_ROOT):
        raise CleaningError("paths_must_stay_in_workspace")
    return target


def _read(path, limit=256 * 1024 * 1024):
    with path.open("rb") as stream:
        result = stream.read(min(path.stat().st_size + 1, limit + 1))
    if len(result) > limit:
        raise CleaningError("configuration_or_profile_too_large")
    return result


def _json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, ensure_ascii=True, allow_nan=False)


def _export(directory, dataset, before, result, config, references):
    after, comparison = reprofile(before, dataset, config, references=references)
    export_dataset(dataset, directory / "cleaned.csv")
    export_dataset(dataset, directory / "cleaned.xlsx")
    after.export_json(directory / "after_profile.json")
    export_result(result, comparison, directory)
    return comparison


def _demo_plan(engine, dataset, report):
    def op(name, tool, category, positions, *, col=None, params=None, depends=()):
        rows = tuple(dataset.row_ids[position - 1] for position in positions)
        issue = next(item for item in report.issues if item.category == category and item.column_id == col
                     and set(rows) <= set(item.affected_row_ids))
        return Operation(id=name, tool=tool, issue_ids=(issue.issue_id,), columns=(col,) if col else (),
                         rows=rows, reason="Documented synthetic fixture correction.",
                         parameters=params or {}, depends_on=depends)

    operations = (
        op("trim", "normalize_text", "outer_whitespace", (7,), col="c2",
           params={"collapse_spaces": True, "normalize_nbsp": True, "unicode_form": "NFC", "remove_characters": ["\u200b"]}),
        op("category_case", "map_categories", "category_representation", (10,), col="c4", params={"mappings": {"active": "Active"}}),
        op("category_typo", "map_categories", "category_spelling_candidate", (11,), col="c4", params={"mappings": {"Actve": "Active"}}),
        op("total", "reconcile_business_values", "rule_product", (13,), col="c9",
           params={"method": "multiply", "operands": ["c7", "c8"], "basis": "Synthetic quantity and unit price are authoritative."}),
        op("lookup", "reconcile_business_values", "rule_accuracy", (27,), col="c4",
           params={"method": "reference", "reference": "verified", "lookup_column": "c1", "reference_key": "lookup_id",
                   "reference_value": "verified_status", "basis": "Synthetic verified status is authoritative."}),
        op("exact", "resolve_duplicates", "exact_duplicate", (20, 23)),
        op("case", "resolve_duplicates", "case_insensitive_duplicate", (21, 24), params={"comparison": "case"}, depends=("exact",)),
        op("space", "resolve_duplicates", "whitespace_normalized_duplicate", (22, 25),
           params={"comparison": "whitespace"}, depends=("case",)),
        op("empty", "remove_empty_rows", "empty_row", (26,)),
    )
    return Plan(fingerprint=dataset.metadata.fingerprint, revision=engine.revision, operations=operations)


def _demo(inputs, output):
    output.mkdir(parents=True, exist_ok=False)
    summaries = []
    for name in SIZES:
        started_run = perf_counter()
        directory = output / name
        directory.mkdir()
        source = inputs / f"{name}.csv"
        dataset = load_dataset(source)
        before = ProfileReport.model_validate_json(_read(inputs / f"{name}_profile.json"))
        config = ProfilingConfig.model_validate_json(_read(inputs / f"{name}_config.json", 1024 * 1024))
        references = {"verified": load_dataset(inputs / f"{name}_reference.csv")}
        engine = CleaningEngine(dataset, before, source_path=source, guard=config, references=references)
        plan = _demo_plan(engine, dataset, before)
        _json(directory / "synthetic_plan.json", plan.model_dump(mode="json"))

        start = perf_counter()
        previews = engine.dry_run(plan)
        dry_seconds = perf_counter() - start
        if engine.revision != plan.revision or not all(p.validation.passed for p in previews):
            codes = ",".join(p.validation.code for p in previews if not p.validation.passed)
            raise CleaningError(f"synthetic_preview_failed:{codes}")
        _json(directory / "preview.json", [p.model_dump(mode="json") for p in previews])
        # Approval is supplied explicitly for these hard-coded synthetic cases only.
        approvals = tuple(Approval(operation_id=p.operation_id, token=p.token) for p in previews if p.token)
        started_execution = perf_counter()
        result = engine.execute(plan, approvals)
        execution_seconds = perf_counter() - started_execution
        if any(op.status != "success" for op in result.operations):
            codes = ",".join(o.code for o in result.operations if o.status != "success")
            raise CleaningError(f"synthetic_execution_failed:{codes}")
        cleaned = engine.snapshot()
        started_export = perf_counter()
        comparison = _export(directory, cleaned, before, result, config, references)
        reprofile_export_seconds = perf_counter() - started_export
        rows = {row: i for i, row in enumerate(cleaned.row_ids)}
        total = Decimal(dataset.frame.iloc[12]["c7"]) * Decimal(dataset.frame.iloc[12]["c8"])
        expected_values = {(7, "c2"): "Julía Example", (10, "c4"): "Active", (11, "c4"): "Active",
                           (13, "c9"): total, (27, "c4"): "Active"}
        expected_removed = {23: 20, 24: 21, 25: 22, 26: None}
        confirmed_cells = sum(cleaned.frame.iloc[rows[dataset.row_ids[position - 1]]][col] == expected
                              for (position, col), expected in expected_values.items())
        actual_removed = {c.row_id: c.retained_row_id for c in result.changes if c.kind == "row_removed"}
        confirmed_rows = sum((row_id := dataset.row_ids[pos - 1]) not in rows and row_id in actual_removed
                             and actual_removed[row_id] == (dataset.row_ids[keep - 1] if keep else None)
                             for pos, keep in expected_removed.items())
        restored = engine.rollback(result.rollback.run_id)
        preserved = restored.frame.equals(dataset.frame) and restored.headers == dataset.headers and (
            restored.row_ids, restored.column_ids, restored.formulas) == (dataset.row_ids, dataset.column_ids, dataset.formulas)
        with source.open("rb") as stream:
            source_preserved = file_digest(stream, "sha256").hexdigest() == dataset.metadata.fingerprint
        summary = {
            "dataset": name, "dimensions_before": comparison.dimensions_before, "dimensions_after": comparison.dimensions_after,
            "operations": len(result.operations), "changed_cells": sum(c.kind == "cell" for c in result.changes),
            "removed_rows": len(actual_removed), "merged_rows": sum(c.tool == "merge_records" for c in result.changes if c.kind == "row_removed"),
            "resolved": len(comparison.resolved), "remaining": len(comparison.remaining), "introduced": len(comparison.introduced),
            "quality_before": comparison.quality_before, "quality_after": comparison.quality_after,
            "overall_before": comparison.overall_before, "overall_after": comparison.overall_after,
            "labeled_cells_correct": confirmed_cells, "labeled_row_removals_correct": confirmed_rows,
            "labeled_changes": len(expected_values) + len(expected_removed),
            "dry_run_seconds": round(dry_seconds, 3), "execute_seconds": round(execution_seconds, 3),
            "reprofile_and_export_seconds": round(reprofile_export_seconds, 3),
            "end_to_end_seconds": round(perf_counter() - started_run, 3),
            "rollback_verified": preserved and engine.revision == plan.revision,
            "source_preserved": source_preserved,
        }
        summaries.append(summary)
        print(json.dumps(summary, ensure_ascii=True), flush=True)
    _json(output / "benchmark_summary.json", summaries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("tools")
    inspect = commands.add_parser("inspect", help="Print the plan fingerprint, revision and issue-to-tool mapping.")
    inspect.add_argument("source")
    inspect.add_argument("--sheet-index", type=int, default=0)
    inspect.add_argument("--findings", required=True)
    demo = commands.add_parser("demo")
    demo.add_argument("--inputs", default="data/stage3-verified")
    demo.add_argument("--output", required=True)
    for name in ("preview", "execute"):
        command = commands.add_parser(name)
        command.add_argument("source")
        command.add_argument("--sheet-index", type=int, default=0)
        command.add_argument("--findings", required=True)
        command.add_argument("--plan", required=True)
        command.add_argument("--config")
        command.add_argument("--reference", action="append", default=[], metavar="NAME=PATH")
        command.add_argument("--output", required=True)
        if name == "execute":
            command.add_argument("--approvals")
    args = parser.parse_args()
    try:
        if args.command == "tools":
            for name, tool in REGISTRY.items():
                print(f"{name} | {tool.risk.value} | {tool.description}")
            return
        if args.command == "demo":
            _demo(_path(args.inputs), _path(args.output))
            return
        source = _path(args.source)
        dataset = load_dataset(source, sheet=args.sheet_index)
        report = ProfileReport.model_validate_json(_read(_path(args.findings)))
        if args.command == "inspect":
            engine = CleaningEngine(dataset, report, source_path=source)
            mappings = [{"issue_id": item.issue_id, "category": item.category, "column_id": item.column_id,
                         "tools": recommend_tools(item)} for item in report.recommendations]
            print(json.dumps({"fingerprint": dataset.metadata.fingerprint, "revision": engine.revision,
                              "mappings": mappings}, ensure_ascii=True))
            return
        config = ProfilingConfig.model_validate_json(_read(_path(args.config), 1024 * 1024)) if args.config else None
        references = {}
        for item in args.reference:
            name, separator, path = item.partition("=")
            if not name or not separator or not path or name in references:
                raise CleaningError("invalid_reference_argument")
            references[name] = load_dataset(_path(path))
        engine = CleaningEngine(dataset, report, source_path=source, guard=config, references=references)
        plan = Plan.model_validate_json(_read(_path(args.plan), 8 * 1024 * 1024))
        output = _path(args.output)
        if args.command == "preview":
            previews = engine.dry_run(plan)
            unsupported = [item.issue_id for item in report.recommendations if not recommend_tools(item)]
            _json(output, {"preview": [p.model_dump(mode="json") for p in previews], "unsupported_issue_ids": unsupported})
            if any(not p.validation.passed for p in previews):
                parser.exit(1, "At least one operation failed preview validation.\n")
        else:
            approvals = TypeAdapter(tuple[Approval, ...]).validate_json(_read(_path(args.approvals), 1024 * 1024)) if args.approvals else ()
            output.mkdir(parents=True, exist_ok=False)
            result = engine.execute(plan, approvals)
            if any(item.status != "success" for item in result.operations):
                _json(output / "incomplete_execution.json", result.model_dump(mode="json", exclude={"changes"}))
                parser.exit(1, "At least one operation did not complete. See the execution status JSON.\n")
            _export(output, engine.snapshot(), report, result, config, references)
    except CleaningError as exc:
        parser.exit(1, f"Cleaning failed: {exc}\n")
    except (ValueError, OSError):
        parser.exit(1, "Cleaning failed. Check source, configuration, plan, and output paths.\n")


if __name__ == "__main__":
    main()
