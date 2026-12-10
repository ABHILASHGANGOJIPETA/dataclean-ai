import csv
from decimal import Decimal

import pytest
from openpyxl import load_workbook

from data_cleaning_agent.cleaning.engine import CleaningEngine
from data_cleaning_agent.cleaning.models import Approval, Operation, Plan
from data_cleaning_agent.cleaning.registry import MAPPING, REGISTRY, recommend_tools
from data_cleaning_agent.cleaning.state import CleaningError
from data_cleaning_agent.ingestion.loader import load_dataset
from data_cleaning_agent.profiling.configuration import ProfilingConfig
from data_cleaning_agent.profiling.engine import profile_dataset
from data_cleaning_agent.profiling.recommendations import recommend
from data_cleaning_agent.reporting.cleaning_report import export_dataset, reprofile
from data_cleaning_agent.reporting.profile_report import Issue


def fixture(tmp_path, headers, rows, categories, config=None):
    path = tmp_path / "source.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows([headers, *rows])
    dataset = load_dataset(path)
    report = profile_dataset(dataset, config)
    for count, (category, column) in enumerate(categories, 1):
        issue = Issue(issue_id=f"test-{count}", category=category, column_id=column, affected_records=0,
                      severity="medium", confidence=1)
        report.issues.append(issue)
        report.recommendations.append(recommend(issue))
    return path, dataset, report, CleaningEngine(dataset, report, source_path=path, guard=config)


def operation(tool, issue="test-1", col="c1", parameters=None, rows=None, identifier="op", deps=()):
    return Operation(id=identifier, tool=tool, issue_ids=(issue,), columns=(col,) if col else (),
                     parameters=parameters or {}, reason="Synthetic test", rows=rows, depends_on=deps)


def plan(engine, *ops, policy="stop"):
    return Plan(fingerprint=engine.snapshot().metadata.fingerprint, revision=engine.revision,
                operations=ops, failure_policy=policy)


def approve(previews, *, restricted=False):
    return tuple(Approval(operation_id=p.operation_id, token=p.token,
                          allow_sensitive_or_identifier_imputation=restricted) for p in previews if p.token)


def test_registry_and_unsupported_mapping():
    assert len(REGISTRY) == 16
    assert all(tool.parameters.model_json_schema() and tool.post_validation for tool in REGISTRY.values())
    assert all(name in REGISTRY for names in MAPPING.values() for name in names)
    categories = {category for tool in REGISTRY.values() for category in tool.issue_categories}
    wired = {name for category in categories for name in recommend_tools(recommend(
        Issue(issue_id="x", category=category, affected_records=1, severity="info", confidence=1)
    ))}
    assert wired | {"derive_column"} == set(REGISTRY)
    item = Issue(issue_id="x", category="formula_cell", affected_records=1, severity="info", confidence=1)
    assert recommend_tools(recommend(item)) == ()


@pytest.mark.parametrize(("method", "data", "parameters", "expected"), [
    ("missing_indicator", ["", "present", "other"], {}, [True, False, False]),
    ("equals", ["Gold", "Silver", "Bronze"], {"equals": "Gold", "if_true": "priority", "if_false": "standard"},
     ["priority", "standard", "standard"]),
    ("extract", ["A|12", "B|34", "C|56"], {"part": 1, "pattern": "[0-9]{2}"}, ["12", "34", "56"]),
    ("date_part", ["2024-01-03", "2024-08-04", "2025-12-05"], {"component": "month"}, [1, 8, 12]),
])
def test_optional_features_are_approved_and_reversible(tmp_path, method, data, parameters, expected):
    _, dataset, _, engine = fixture(tmp_path, ["source"], [[value] for value in data], [])
    op = operation("derive_column", "operator-feature", parameters={
        "method": method, "output": "Derived feature", "sources": ["c1"], **parameters,
    })
    draft = plan(engine, op)
    preview = engine.dry_run(draft)
    assert preview[0].approval_required and preview[0].validation.passed
    result = engine.execute(draft, approve(preview))
    assert result.operations[0].status == "success"
    assert list(engine.snapshot().frame.iloc[:, -1]) == expected
    assert engine.snapshot().frame["c1"].equals(dataset.frame["c1"])
    engine.rollback(result.rollback.run_id)
    assert engine.snapshot().frame.equals(dataset.frame)


def test_group_anomalies_composite_duplicates_and_reviewed_index(tmp_path):
    rows = [[i, "A" if i < 5 else "B", str(i % 5), (10 if i < 5 else 100) + i % 5] for i in range(10)]
    rows[4][3] = 200
    rows[1][2] = rows[0][2]
    config = ProfilingConfig(duplicate_keys=(("cohort", "slot"),), outlier_groups={"value": ("cohort",)})
    _, dataset, report, engine = fixture(tmp_path, ["Index", "cohort", "slot", "value"], rows, [], config)
    grouped = next(issue for issue in report.issues if issue.category == "group_iqr_outlier")
    assert grouped.affected_row_ids == [dataset.row_ids[4]]
    composite = next(issue for issue in report.issues if issue.category == "conflicting_identifier"
                     and issue.evidence.get("key_type") == "composite")
    assert composite.affected_row_ids == list(dataset.row_ids[:2])
    investigate = operation("treat_outliers", grouped.issue_id, "c4", {"groups": ["c2"], "action": "flag"})
    ordinal = next(issue for issue in report.issues if issue.category == "sequential_index_candidate")
    drop = operation("align_schema", ordinal.issue_id, "c1", {"drop": ["c1"], "index_columns": ["c1"]}, identifier="drop")
    draft = plan(engine, investigate, drop)
    preview = engine.dry_run(draft)
    assert preview[0].flags == (dataset.row_ids[4],) and not preview[0].approval_required
    assert preview[1].approval_required
    assert all(operation.status == "success" for operation in engine.execute(draft, approve(preview)).operations)
    assert engine.snapshot().headers == ("cohort", "slot", "value")


def test_dry_run_approval_scope_replay_and_rollback(tmp_path):
    path, dataset, _, engine = fixture(tmp_path, ["note"], [[" Résumé\u00a0  texto\u200d "], ["other"]],
                                       [("outer_whitespace", "c1")])
    original = path.read_bytes()
    op = operation("normalize_text", parameters={"collapse_spaces": True, "normalize_nbsp": True, "case": "lower"})
    selected = plan(engine, op)
    preview = engine.dry_run(selected)
    assert preview[0].changed_cells == 1 and preview[0].approval_required
    assert engine.snapshot().frame.equals(dataset.frame)
    assert engine.execute(selected).operations[0].status == "approval_required"
    altered = plan(engine, op.model_copy(update={"parameters": {"case": "upper"}}))
    assert engine.execute(altered, approve(preview)).operations[0].status == "approval_required"
    result = engine.execute(selected, approve(preview))
    assert result.operations[0].status == "success"
    assert engine.snapshot().frame.iloc[0, 0] == "résumé texto\u200d"
    change = result.changes[0]
    assert change.row_id == dataset.row_ids[0] and change.column_id == "c1"
    assert "Résumé" not in result.model_dump_json()
    assert engine.rollback(result.rollback.run_id).frame.equals(dataset.frame)
    with pytest.raises(CleaningError, match="already_executed"):
        engine.execute(selected, approve(preview))
    assert path.read_bytes() == original


@pytest.mark.parametrize(("params", "expected"), [
    ({"method": "mean"}, Decimal("4")),
    ({"method": "median", "groups": ["c2"]}, Decimal("3")),
    ({"method": "mode", "groups": ["c2"]}, "2"),
    ({"method": "constant", "value": 7, "when": {"column": "c2", "equals": "A"}}, 7),
    ({"method": "forward", "groups": ["c2"], "order_by": "c3"}, "2"),
    ({"method": "backward", "groups": ["c2"], "order_by": "c3"}, "4"),
])
def test_missing_strategies(tmp_path, params, expected):
    _, _, _, engine = fixture(tmp_path, ["metric", "group", "order"],
                              [["2", "A", "1"], ["2", "A", "2"], ["", "A", "3"], ["4", "A", "4"],
                               ["6", "A", "5"], ["6", "B", "1"]], [("empty_string", "c1")])
    selected = plan(engine, operation("impute_missing", parameters={**params, "context": "Reviewed synthetic sequence."}))
    result = engine.execute(selected, approve(engine.dry_run(selected)))
    assert result.operations[0].status == "success"
    assert engine.snapshot().frame.iloc[2, 0] == expected


def test_protected_identifier_imputation_and_hidden_markers(tmp_path):
    _, dataset, _, engine = fixture(tmp_path, ["id"], [["0001"], ["Unknown"]],
                                   [("hidden_missing_candidate", "c1"), ("empty_string", "c1")])
    replace = operation("normalize_missing_markers", parameters={"markers": ["unknown"]}, identifier="marker")
    fill = operation("impute_missing", "test-2", parameters={"method": "constant", "context": "Verified source", "value": "0002"},
                     identifier="fill", deps=("marker",))
    selected = plan(engine, fill, replace)
    previews = engine.dry_run(selected)
    assert [p.operation_id for p in previews] == ["marker", "fill"]
    assert engine.execute(selected, approve(previews, restricted=True)).operations[1].status == "success"
    assert engine.snapshot().frame.iloc[1, 0] == "0002"
    assert dataset.frame.iloc[1, 0] == "Unknown"


def test_protected_imputation_requires_separate_authorization(tmp_path):
    _, _, _, engine = fixture(tmp_path, ["id", "note"], [["0001", "one"], ["", "two"]], [("empty_string", "c1")])
    selected = plan(engine, operation("impute_missing", parameters={"method": "constant", "value": "0002", "context": "Review"}))
    approvals = approve(engine.dry_run(selected))
    assert engine.execute(selected, approvals).operations[0].status == "approval_required"
    assert engine.snapshot().frame.iloc[1, 0] == ""


@pytest.mark.parametrize(("tool", "category", "values", "params", "expected"), [
    ("convert_numeric", "currency_formats", ["€1.234,50", "2M", "50%"],
     {"currency_symbols": ["€"], "decimal_separator": ",", "thousands_separator": ".", "abbreviations": True,
      "percentage": "fraction"}, [Decimal("1234.50"), Decimal("2000000"), Decimal(".5")]),
    ("normalize_dates", "date_formats", ["31/01/2024", "02/02/2024"],
     {"formats": ["%d/%m/%Y"]}, ["2024-01-31", "2024-02-02"]),
    ("normalize_boolean", "mixed_data_types", ["Yes", "0", "TRUE"], {"false_values": ["no", "0"]}, [True, False, True]),
    ("map_categories", "category_representation", ["Actve", "Active"],
     {"mappings": {"Actve": "Active"}, "reference": ["Active"]}, ["Active", "Active"]),
    ("convert_units", "measurement_units", ["1000 g", "500 g", "3 lb"], {"source": "g", "target": "kg"},
     ["1.000 kg", "0.500 kg", "3 lb"]),
    ("protect_sensitive_values", "sensitive_column", ["example@example.test", "unknown"],
     {"method": "email"}, ["[masked]@example.test", "[redacted]"]),
])
def test_conversion_tools(tmp_path, tool, category, values, params, expected):
    _, _, _, engine = fixture(tmp_path, ["field"], [[value] for value in values], [(category, "c1")])
    selected = plan(engine, operation(tool, parameters=params))
    previews = engine.dry_run(selected)
    assert previews[0].validation.passed, previews[0].validation.code
    assert engine.execute(selected, approve(previews)).operations[0].status == "success"
    assert engine.snapshot().frame.iloc[:, 0].tolist() == expected


def test_ambiguous_dates_and_flags_only_outliers(tmp_path):
    _, dataset, _, engine = fixture(tmp_path, ["date", "measure"],
                                   [["03/04/2024", n] for n in ["1", "2", "3", "4", "100"]],
                                   [("ambiguous_date", "c1"), ("iqr_outlier", "c2")])
    selected = plan(engine,
                    operation("normalize_dates", identifier="dates", parameters={"formats": ["%m/%d/%Y", "%d/%m/%Y"]}),
                    operation("treat_outliers", "test-2", col="c2", identifier="flags"))
    previews = engine.dry_run(selected)
    assert len(previews[0].flags) == 5
    assert previews[1].flags == (dataset.row_ids[-1],)
    assert not previews[1].approval_required
    engine.execute(selected, approve(previews))
    assert engine.snapshot().frame.equals(dataset.frame)


def test_duplicate_merge_and_schema_rollback(tmp_path):
    _, dataset, _, engine = fixture(tmp_path, ["ID", "label", "gap"],
                                   [["1", "", ""], ["1", "extra", ""], ["2", "distinct", ""], ["2", "distinct", ""]],
                                   [("duplicate_identifier", "c1"), ("exact_duplicate", None), ("empty_column", "c3")])
    merge = operation("merge_records", col=None, rows=dataset.row_ids[:2], identifier="merge",
                      parameters={"retain": dataset.row_ids[0], "incoming": dataset.row_ids[1], "identity_basis": "Verified entity"})
    exact = operation("resolve_duplicates", "test-2", col=None, rows=dataset.row_ids[2:], identifier="exact")
    drop = operation("align_schema", "test-3", col=None, identifier="drop", parameters={"drop": ["c3"], "order": ["c2", "c1"]})
    selected = plan(engine, merge, exact, drop)
    previews = engine.dry_run(selected)
    assert all(p.validation.passed for p in previews)
    report = engine.execute(selected, approve(previews))
    assert all(p.status == "success" for p in report.operations)
    assert engine.snapshot().column_ids == ("c2", "c1")
    assert engine.snapshot().frame.iloc[0, 0] == "extra"
    assert sum(c.kind == "row_removed" for c in report.changes) == 2
    assert engine.rollback(report.rollback.run_id).frame.equals(dataset.frame)


def test_merge_conflicts_and_invalid_dependency_are_exposed(tmp_path):
    _, dataset, _, engine = fixture(tmp_path, ["id", "label"], [["1", "one"], ["1", "other"]],
                                   [("conflicting_identifier", "c1")])
    merge = operation("merge_records", col=None, rows=dataset.row_ids, identifier="merge",
                      parameters={"retain": dataset.row_ids[0], "incoming": dataset.row_ids[1], "identity_basis": "Same record"})
    selected = plan(engine, merge)
    result = engine.execute(selected)
    assert result.operations[0].preview.conflicts == 1
    assert result.operations[0].status == "failure"
    assert engine.snapshot().frame.equals(dataset.frame)
    cycle = plan(engine, merge.model_copy(update={"depends_on": ("merge",)}))
    with pytest.raises(CleaningError, match="dependencies"):
        engine.dry_run(cycle)


def test_validation_rollback_stale_and_formula_safe_exports(tmp_path):
    config = ProfilingConfig.model_validate({"rules": [{"kind": "range", "column": "qty", "minimum": "0"}]})
    path, dataset, _, engine = fixture(tmp_path, ["qty", "=HEADER"], [["2", "=2+3"], ["8", "\t@SUM(1)"]],
                                       [("rule_range", "c1")], config)
    selected = plan(engine, operation("reconcile_business_values",
                                     parameters={"method": "constant", "value": -5, "basis": "Test invalid edit"}))
    assert engine.dry_run(selected)[0].validation.code == "new_business_rule_violations"
    assert engine.execute(selected).operations[0].status == "failure"
    assert engine.snapshot().frame.equals(dataset.frame)
    output = tmp_path / "out.xlsx"
    export_dataset(dataset, output)
    workbook = load_workbook(output)
    assert workbook.active["B1"].value == "'=HEADER" and workbook.active["B2"].data_type == "s"
    workbook.close()
    csv_output = tmp_path / "out.csv"
    export_dataset(dataset, csv_output)
    assert "'=2+3" in csv_output.read_text(encoding="utf-8-sig")
    with pytest.raises(FileExistsError):
        export_dataset(dataset, path)
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(CleaningError, match="stale_source_file"):
        engine.dry_run(selected)


def test_comparison_and_category_suggestion_boundaries(tmp_path):
    _, dataset, before, engine = fixture(tmp_path, ["status"], [["Active"], ["Actve"], ["Active"]],
                                         [("category_spelling_candidate", "c1")])
    suggest = operation("map_categories", parameters={"suggest": True, "reference": ["Active"], "similarity": 80})
    selected = plan(engine, suggest)
    preview = engine.dry_run(selected)[0]
    assert preview.changed_cells == 0 and len(preview.evidence) == 1 and not preview.approval_required
    assert "Active" not in preview.model_dump_json()
    _, comparison = reprofile(before, dataset)
    assert comparison.dimensions_before == comparison.dimensions_after
    assert comparison.overall_before == comparison.overall_after


def test_arithmetic_numeric_and_bad_tool_status(tmp_path):
    _, _, _, engine = fixture(tmp_path, ["total", "quantity", "price"], [["99", "2", "4"]],
                               [("rule_product", "c1")])
    fix = operation("reconcile_business_values", parameters={"method": "multiply", "basis": "Reviewed inputs",
                                                            "operands": ["c2", "c3"]}, identifier="fix")
    unknown = operation("unknown_tool", identifier="unknown")
    invalid = operation("reconcile_business_values", parameters={"method": "eval"}, identifier="invalid")
    selected = plan(engine, fix, unknown, invalid, policy="continue")
    results = engine.execute(selected, approve(engine.dry_run(selected)))
    assert [result.status for result in results.operations] == ["success", "failure", "failure"]
    assert engine.snapshot().frame.iloc[0, 0] == Decimal(8)


@pytest.mark.parametrize(("action", "extra", "expected"), [
    ("clip", {"lower": "0", "upper": "10"}, Decimal("10")),
    ("winsorize", {"percentile": 25}, Decimal("4")),
    ("replace", {"replacement": "5", "business_basis": "Approved synthetic cap"}, Decimal("5")),
])
def test_outlier_edits_need_approval(tmp_path, action, extra, expected):
    _, _, _, engine = fixture(tmp_path, ["measure"], [["1"], ["2"], ["3"], ["4"], ["100"]], [("iqr_outlier", "c1")])
    selected = plan(engine, operation("treat_outliers", parameters={"action": action, **extra}))
    preview = engine.dry_run(selected)
    assert preview[0].approval_required and preview[0].changed_cells == 1
    assert engine.execute(selected).operations[0].status == "approval_required"
    assert engine.execute(selected, approve(preview)).operations[0].status == "success"
    assert engine.snapshot().frame.iloc[-1, 0] == expected


def test_dates_require_complete_formats(tmp_path):
    _, _, _, engine = fixture(tmp_path, ["date"], [["30/04"]], [("date_formats", "c1")])
    selected = plan(engine, operation("normalize_dates", parameters={"formats": ["%d/%m"]}))
    assert engine.dry_run(selected)[0].validation.code == "invalid_parameters_or_input"


def test_sensitive_pseudonym_uses_trusted_key_and_masked_records(tmp_path):
    _, dataset, report, engine = fixture(tmp_path, ["email"], [["private@example.test"], ["private@example.test"]],
                                         [("sensitive_column", "c1")])
    op = operation("protect_sensitive_values", parameters={"method": "pseudonym"})
    assert engine.dry_run(plan(engine, op))[0].validation.code == "trusted_pseudonym_key_required"
    trusted = CleaningEngine(dataset, report, pseudonym_key=b"a" * 32)
    selected = plan(trusted, op)
    result = trusted.execute(selected, approve(trusted.dry_run(selected)))
    tokens = trusted.snapshot().frame.iloc[:, 0].tolist()
    assert tokens[0] == tokens[1] and tokens[0].startswith("p_")
    assert "private@example.test" not in result.model_dump_json()
    assert trusted.rollback(result.rollback.run_id).frame.equals(dataset.frame)


def test_failure_skips_dependent_and_continues_independent_operation(tmp_path):
    _, _, _, engine = fixture(tmp_path, ["note"], [[" text "]], [("outer_whitespace", "c1")])
    unknown = operation("unknown_tool", identifier="failure")
    dependent = operation("normalize_text", identifier="dependent", deps=("failure",))
    independent = operation("normalize_text", identifier="independent")
    selected = plan(engine, dependent, unknown, independent, policy="continue")
    result = engine.execute(selected)
    assert {item.preview.operation_id: item.status for item in result.operations} == {
        "failure": "failure", "dependent": "skipped", "independent": "success",
    }
    assert engine.snapshot().frame.iloc[0, 0] == "text"


def test_numeric_conversion_preserves_identifier_column(tmp_path):
    _, _, _, engine = fixture(tmp_path, ["account_id"], [["00123"], ["00124"]],
                              [("numeric_stored_as_text", "c1")])
    selected = plan(engine, operation("convert_numeric"))
    assert engine.dry_run(selected)[0].validation.code == "identifier_numeric_conversion_forbidden"
