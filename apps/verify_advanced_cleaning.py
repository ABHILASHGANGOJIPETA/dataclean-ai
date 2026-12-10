"""Offline labeled, multi-domain Stage 7.2 verification."""
import argparse
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from openpyxl import Workbook

from data_cleaning_agent.application.service import ManualPlanner
from data_cleaning_agent.cleaning.cli import _path
from data_cleaning_agent.ingestion.loader import load_dataset
from data_cleaning_agent.planning.agent import Agent
from data_cleaning_agent.planning.contracts import Recipe, State
from data_cleaning_agent.planning.governed_run import Grant, GovernedRun
from data_cleaning_agent.profiling.configuration import ProfilingConfig
from data_cleaning_agent.profiling.engine import profile_dataset
from data_cleaning_agent.reporting.cleaning_report import compare_reports, export_dataset
from data_cleaning_agent.storage.governance_cli import DEMO_AUTHORITY
from data_cleaning_agent.storage.ledger import Ledger


def label_scores(expected, actual):
    tp, fp, fn = len(expected & actual), len(actual - expected), len(expected - actual)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": tp / (tp + fp) if tp + fp else None,
            "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None}


def cases():
    sales = [(f"S{i:05d}", i % 7 + 1, 2, 999 if i == 10 else (i % 7 + 1) * 2,
              " Cleared " if i == 32 else "Cleared") for i in range(12500)]
    yield "sales.csv", ("identifier", "qty", "unit_cost", "total", "status"), sales, {
        "rules": [{"kind": "product", "column": "total", "other_column": "qty", "factor_column": "unit_cost"}]},
    # Each detector label is a finding category and a zero-based source position.
    hr = [(f"H{i:05d}", "PENDING ENTRY" if i == 14 else "Onsite") for i in range(1000)]
    yield "hr.xlsx", ("identifier", "shift"), hr, {"missing_markers": ["pending entry"]}
    bank = [(f"{i:08d}", "$12.50" if i == 25 else str(i % 15 + 1)) for i in range(10000)]
    yield "banking.csv", ("account_identifier", "amount"), bank, {
        "rules": [{"kind": "type", "column": "amount", "expected_type": "numeric"}]}
    education = [(f"E{i:05d}", "12/31/2025" if i == 7 else "2025-12-30") for i in range(1000)]
    yield "education.xlsx", ("identifier", "enrollment_date"), education, {
        "rules": [{"kind": "regex", "column": "enrollment_date", "pattern": r"\d{4}-\d{2}-\d{2}"}]}
    inventory = [(f"I{i:05d}", f"Zone-{i % 6}") for i in range(49740)]
    yield "inventory.csv", ("identifier", "zone"), inventory + inventory[:260], {}
    generic = [(f"U{i:05d}", "Unclassified") for i in range(1000)]
    yield "unfamiliar-clean.xlsx", ("identifier", "cluster"), generic, {}


TRUTH = {
    "sales": ({"rule_product": {10}, "outer_whitespace": {32}}, {(10, "c4"): Decimal(8), (32, "c5"): "Cleared"}, set()),
    "hr": ({"hidden_missing_candidate": {14}}, {(14, "c2"): None}, set()),
    "banking": ({"rule_type": {25}}, {(25, "c2"): Decimal("12.50")}, set()),
    "education": ({"rule_regex": {7}}, {(7, "c2"): "2025-12-31"}, set()),
    "inventory": ({"exact_duplicate": set(range(260)) | set(range(49740, 50000))}, {}, set(range(49740, 50000))),
    "unfamiliar-clean": ({}, {}, set()),
}
STRATEGIES = {
    "sales": ("rule_product", "reconcile_business_values", "c4", 10,
              {"basis": "Synthetic unit cost is authoritative.", "method": "multiply", "operands": ["c2", "c3"]}),
    "hr": ("hidden_missing_candidate", "normalize_missing_markers", "c2", 14, {"markers": ["pending entry"]}),
    "banking": ("rule_type", "convert_numeric", "c2", 25, {"currency_symbols": ["$"], "invalid": "fail"}),
    "education": ("date_formats", "normalize_dates", "c2", 7, {"formats": ["%m/%d/%Y"], "invalid": "fail"}),
}


def write_fixture(path, headers, rows):
    if path.suffix == ".xlsx":
        book = Workbook(write_only=True)
        sheet = book.create_sheet()
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        book.save(path)
    else:
        with path.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(headers)
            writer.writerows(rows)


def evaluate(path, settings, folder):
    started = perf_counter()
    name = path.stem
    fingerprint = sha256(path.read_bytes()).hexdigest()
    source = working = load_dataset(path)
    config = ProfilingConfig(fuzzy_budget=0, **settings)
    baseline = current = profile_dataset(working, config)
    positions = {row: index for index, row in enumerate(source.row_ids)}
    expected_findings, expected_changes, expected_removed = TRUTH[name]
    expected_detection = {(category, index) for category, rows in expected_findings.items() for index in rows}
    detection = {(issue.category, positions[row]) for issue in baseline.issues
                 if issue.category in expected_findings for row in issue.affected_row_ids}
    ledger = Ledger(folder / "runs.sqlite3", DEMO_AUTHORITY.workspace)
    edits, removals, tools, statuses = {}, set(), Counter(), Counter()
    iterations = 2 if name == "inventory" else 1
    for index in range(iterations):
        agent = Agent(working, current, None, config=config, source_path=path,
                      local_fallback=ManualPlanner(enhanced=True))
        session = GovernedRun(ledger, agent)
        recipes = ()
        if index == 0 and name in STRATEGIES:
            category, tool, column, position, parameters = STRATEGIES[name]
            row = source.row_ids[position]
            issue = next(item for item in current.issues if item.category == category and row in item.affected_row_ids)
            recipes = (Recipe(id="verified-strategy", issue_id=issue.issue_id, tool=tool, columns=(column,),
                              rows=(row,), parameters=parameters),)
        preview = session.propose(recipes, include_memory=False)
        if name == "unfamiliar-clean":
            assert preview.state == State.NEEDS_REVIEW and agent.plan is None, preview.code
            break
        assert preview.state in {State.PREVIEW_READY, State.AWAITING_APPROVAL}, preview.code
        # Synthetic fixture approvals are explicit and fresh for each exact preview.
        grants = tuple(Grant(operation_id=operation, challenge=challenge)
                       for operation, challenge in session.challenges().items())
        result = session.execute(DEMO_AUTHORITY, grants)
        assert result.state == State.COMPLETED, result.code
        working, current = agent.dataset, agent.profile
        locations = {row: index for index, row in enumerate(working.row_ids)}
        for change in result.execution.changes:
            if change.kind == "row_removed":
                removals.add(positions[change.row_id])
            elif change.kind == "cell":
                edits[positions[change.row_id], change.column_id] = working.frame.at[
                    locations[change.row_id], change.column_id]
        tools.update(operation.preview.tool for operation in result.execution.operations)
        statuses.update(operation.status for operation in result.execution.operations)
    expected = {("cell", slot, value) for slot, value in expected_changes.items()} | {
        ("remove", row) for row in expected_removed}
    actual = {("cell", slot, value) for slot, value in edits.items()} | {("remove", row) for row in removals}
    comparison = compare_reports(baseline, current)
    assert detection == expected_detection and actual == expected, (name, label_scores(expected, actual))
    export_dataset(working, folder / f"{name}-cleaned.csv")
    export_dataset(working, folder / f"{name}-cleaned.xlsx")
    assert fingerprint == sha256(path.read_bytes()).hexdigest() and ledger.verify_audit()
    return {"domain": name, "format": path.suffix, "rows_before": source.metadata.rows,
            "rows_after": working.metadata.rows, "labeled_detection": label_scores(expected_detection, detection),
            "labeled_correction": label_scores(expected, actual), "tools": dict(tools), "statuses": dict(statuses),
            "changed_cells": len(edits), "removed_rows": len(removals), "baseline_findings": len(baseline.issues),
            "resolved": len(comparison.resolved), "remaining": len(comparison.remaining),
            "introduced": [issue.category for issue in current.issues if issue.issue_id in comparison.introduced],
            "before": comparison.overall_before, "after": comparison.overall_after,
            "seconds": round(perf_counter() - started, 3), "source_preserved": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=_path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    report = []
    for filename, headers, rows, config in cases():
        path = args.output / filename
        write_fixture(path, headers, rows)
        report.append(evaluate(path, config, args.output))
        print(json.dumps(report[-1]), flush=True)
        (args.output / "verification.json").write_text(json.dumps(report, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
