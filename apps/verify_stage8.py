"""Evaluate independent, synthetic Stage 8 fixtures through the offline FastAPI workflow."""
import argparse
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from fastapi.testclient import TestClient
from pandas import isna

from apps.api import create_app
from apps.verify_advanced_cleaning import write_fixture
from data_cleaning_agent.application.catalog import Catalog
from data_cleaning_agent.cleaning.registry import REGISTRY
from data_cleaning_agent.config import PROJECT_ROOT
from data_cleaning_agent.ingestion.loader import load_dataset
from data_cleaning_agent.reporting.cleaning_report import export_dataset

ACTIVE = {"profiling", "planning", "executing", "evaluating"}
DETECTORS = {"rule_product", "hidden_missing_candidate", "rule_type", "rule_regex",
             "exact_duplicate", "ambiguous_date"}
WORKSPACE = "stage8-synthetic"


@dataclass
class Strategy:
    finding: str
    tool: str
    column: str
    rows: tuple[int, ...]
    parameters: dict
    risk: str


@dataclass
class Fixture:
    name: str
    headers: tuple[str, ...]
    rows: list[tuple]
    findings: set[tuple[str, str | None, int]]
    edits: dict[tuple[int, str], object] = field(default_factory=dict)
    removed: set[int] = field(default_factory=set)
    config: dict = field(default_factory=dict)
    strategy: Strategy | None = None
    deferrals: set[tuple[str, str | None, int]] = field(default_factory=set)


def fixtures():
    rng = Random(83291)
    positions = (29, 607)
    sales = []
    truth = {}
    for i in range(1000):
        units, rate = rng.randint(2, 12), rng.randint(4, 20)
        total = units * rate
        sales.append((f"ORD-{i:06}", units, rate, total + 7 if i in positions else total))
        if i in positions:
            truth[i, "c4"] = Decimal(total)
    yield Fixture("sales-orders.csv", ("order_id", "units", "unit_price", "line_total"), sales,
                  {("rule_product", "c4", i) for i in positions}, truth,
                  config={"rules":[{"kind":"product","column":"line_total","other_column":"units","factor_column":"unit_price"}]},
                  strategy=Strategy("rule_product", "reconcile_business_values", "c4", positions,
                                    {"method":"multiply","operands":["c2","c3"],"basis":"Synthetic invoice rate card"}, "high"))

    positions = (47, 311)
    hr = [(f"HIRE-{i:05}", "SHIFT UNRECORDED" if i in positions else ("Field" if i % 3 else "Office"))
          for i in range(1024)]
    yield Fixture("hr-shifts.xlsx", ("staff_code", "shift_status"), hr,
                  {("hidden_missing_candidate", "c2", i) for i in positions},
                  {(i, "c2"): None for i in positions}, config={"missing_markers":["shift unrecorded"]},
                  strategy=Strategy("hidden_missing_candidate", "normalize_missing_markers", "c2", positions,
                                    {"markers":["shift unrecorded"]}, "medium"))

    positions = (71, 8781)
    banking = [(f"TX-{i:06}", "$27.75" if i in positions else rng.randint(12, 999)) for i in range(10000)]
    yield Fixture("banking-postings.xlsx", ("entry_code", "amount"), banking,
                  {("rule_type", "c2", i) for i in positions}, {(i, "c2"):Decimal("27.75") for i in positions},
                  config={"rules":[{"kind":"type","column":"amount","expected_type":"numeric"}]},
                  strategy=Strategy("rule_type", "convert_numeric", "c2", positions,
                                    {"currency_symbols":["$"],"invalid":"fail"}, "medium"))

    positions = (13, 57)
    education = [(f"ENR-{i:05}", "02/19/2027" if i in positions else "2027-02-16") for i in range(257)]
    yield Fixture("education-enrollment.xlsx", ("enrollment_id", "start_date"), education,
                  {("rule_regex", "c2", i) for i in positions}, {(i, "c2"):"2027-02-19" for i in positions},
                  config={"rules":[{"kind":"regex","column":"start_date","pattern":r"\d{4}-\d{2}-\d{2}"}]},
                  strategy=Strategy("date_formats", "normalize_dates", "c2", positions,
                                    {"formats":["%m/%d/%Y"],"invalid":"fail"}, "medium"))

    origin = tuple(rng.sample(range(49989), 11))
    redundant = set(range(49989, 50000))
    inventory = [(f"STOCK-{i:06}", f"Sector-{i % 9}") for i in range(49989)]
    inventory.extend(inventory[i] for i in origin)
    yield Fixture("inventory-ledger.csv", ("stock_id", "location"), inventory,
                  {("exact_duplicate", None, i) for i in set(origin) | redundant}, removed=redundant)

    uncertain = {("ambiguous_date", "c2", 42)}
    general = [(f"CASE-{i:04}", "03/04/2027" if i == 42 else "2027-04-11") for i in range(120)]
    yield Fixture("general-review.xlsx", ("case_id", "review_date"), general, uncertain, deferrals=uncertain)
    for suffix in ("csv", "xlsx"):
        rows = [(f"CONTROL-{i:04}", ("North", "West", "South")[i % 3]) for i in range(128)]
        yield Fixture(f"general-clean-control.{suffix}", ("case_id", "region"), rows, set())


def score(expected: set, observed: set) -> dict:
    tp, fp, fn = len(expected & observed), len(observed - expected), len(expected - observed)
    return summarize(tp, fp, fn)


def summarize(tp: int, fp: int, fn: int) -> dict:
    return {"tp":tp, "fp":fp, "fn":fn, "precision":tp / (tp + fp) if tp + fp else None,
            "recall":tp / (tp + fn) if tp + fn else None,
            "f1":2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None}


def scalar(value):
    if isna(value):
        return None
    if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
        return Decimal(str(value))
    return value


def compare_cells(original, cleaned) -> tuple[dict, set[int], set[str]]:
    original_rows = dict(zip(original.row_ids, original.frame.itertuples(index=False, name=None)))
    cleaned_rows = dict(zip(cleaned.row_ids, cleaned.frame.itertuples(index=False, name=None)))
    after_columns = {key: i for i, key in enumerate(cleaned.column_ids)}
    edits, removed = {}, set()
    for index, (row_id, before) in enumerate(original_rows.items()):
        after = cleaned_rows.get(row_id)
        if after is None:
            removed.add(index)
            continue
        for key, value in zip(original.column_ids, before):
            if key in after_columns:
                new = scalar(after[after_columns[key]])
                if scalar(value) != new:
                    edits[index, key] = new
    structure = {f"added:{key}" for key in set(cleaned.column_ids) - set(original.column_ids)}
    structure |= {f"removed:{key}" for key in set(original.column_ids) - set(cleaned.column_ids)}
    structure |= {f"new-row:{key}" for key in set(cleaned.row_ids) - set(original.row_ids)}
    return edits, removed, structure


def call(client, method: str, path: str, **kwargs):
    response = client.request(method, path, **kwargs)
    if not response.is_success:
        raise RuntimeError(f"{method} {path} returned {response.status_code}")
    return response


def wait_job(client, path: str) -> dict:
    start = perf_counter()
    while perf_counter() - start < 180:
        result = call(client, "GET", path).json()
        if result["state"] not in ACTIVE:
            return result
        sleep(.1)
    raise TimeoutError("Synthetic job exceeded 180 seconds")


def row_position(row_id: str) -> int:
    return int(row_id.rsplit(":r", 1)[1]) - 2


def run_fixture(case: Fixture, source: Path, workspace: Path, client, mode: str) -> dict:
    started = perf_counter()
    source_bytes = source.read_bytes()
    source_digest = sha256(source_bytes).hexdigest()
    seconds = {}
    start = perf_counter()
    dataset = call(client, "POST", "/datasets", params={"name":source.name}, content=source_bytes,
                   headers={"Content-Type":"application/octet-stream"}).json()
    seconds["ingestion_wall"] = perf_counter() - start
    dataset_path = "/datasets/" + dataset["id"]
    start = perf_counter()
    call(client, "POST", dataset_path + "/profile", json={"config": {"fuzzy_budget": 0, **case.config}})
    state = wait_job(client, dataset_path)
    assert state["state"] == "profile_ready"
    seconds["profiling_wall"] = perf_counter() - start
    start = perf_counter()
    page = call(client, "GET", dataset_path + "/preview", params={"limit":25,"offset":len(case.rows)-25})
    seconds["preview_api"] = perf_counter() - start
    assert len(page.json()["rows"]) == 25
    exact_profile = workspace / "datasets" / dataset["id"] / "profile.json"
    profile = json.loads(exact_profile.read_bytes())
    detection = {(item["category"], item["column_id"], row_position(row))
                 for item in profile["issues"] if item["category"] in DETECTORS for row in item["affected_row_ids"]}
    original = load_dataset(source)
    config_recipe = case.strategy
    recipes = []
    if config_recipe:
        scope = {original.row_ids[index] for index in config_recipe.rows}
        issue = next((item for item in profile["issues"] if item["category"] == config_recipe.finding
                      and item["column_id"] == config_recipe.column and scope <= set(item["affected_row_ids"])), None)
        if issue:
            recipes.append({"id":"reviewed-strategy","issue_id":issue["issue_id"],"tool":config_recipe.tool,
                            "columns":[config_recipe.column],"rows":sorted(scope),"parameters":config_recipe.parameters})
    start = perf_counter()
    queued = call(client, "POST", dataset_path + "/plans", json={"mode":mode,"recipes":recipes})
    run = queued.json()
    run_path = "/runs/" + run["id"]
    run = wait_job(client, run_path)
    seconds["planning_with_preview_wall"] = perf_counter() - start
    planning_phases = (run.get("job") or {}).get("seconds", {})
    seconds["dry_run_preview"] = planning_phases.get("generating_dry_run")
    plan = call(client, "GET", run_path + "/plan").json()
    expected_tools = {config_recipe.tool} if config_recipe else {"resolve_duplicates"} if case.removed else set()
    selected = plan["plan"]
    preview_by_id = {item["operation_id"]:item for item in plan["previews"]}
    assert all(item["tool"] in REGISTRY for item in selected)
    covered_deferrals = {(item["type"], item["column_id"], index)
                         for item in plan["findings"].values() if not item["operation_ids"] and item["reason"]
                         for kind,col,index in case.deferrals if item["type"] == kind and item["column_id"] == col
                         and (kind,col,index) in detection}
    session = client.app.state.service.sessions.get(run["id"])
    matching = [operation for operation in (session.agent.plan.operations if session else ())
                if operation.id == "reviewed-strategy"]
    checks = {
        "expected_tools": sorted(expected_tools), "selected_tools": [item["tool"] for item in selected],
        "correct_tool_selections": sum(tool in {item["tool"] for item in selected} for tool in expected_tools),
        "unlabeled_operation_count": sum(item["tool"] not in expected_tools for item in selected),
        "curated_target_correct": bool(matching and set(matching[0].rows or ()) == scope
                                       and matching[0].columns == (config_recipe.column,)) if config_recipe else None,
        "curated_parameters_correct": bool(matching and all(matching[0].parameters.get(key) == value
                                          for key,value in config_recipe.parameters.items())) if config_recipe else None,
        "curated_risk_correct": preview_by_id.get("reviewed-strategy", {}).get("risk") == config_recipe.risk if config_recipe else None,
        "expected_deferrals": len(case.deferrals), "observed_deferrals": len(covered_deferrals),
    }
    edited, removed, structure = {}, set(), set()
    comparison = None
    execution_phases = None
    confirmation = {"revision":run["revision"],"confirm":True}
    approval_count = len(plan["requests"])
    if session:
        if approval_count:
            assert client.post(run_path + "/execute", json=confirmation).status_code == 409
        for requirement in plan["requests"]:
            call(client, "POST", run_path + "/operations/" + requirement["operation_id"] + "/review",
                 json={"revision":run["revision"],"decision":"approve"})
        start = perf_counter()
        call(client, "POST", run_path + "/execute", json=confirmation)
        run = wait_job(client, run_path)
        seconds["execution_validation_and_publication_wall"] = perf_counter() - start
        execution_phases = (run.get("job") or {}).get("seconds")
        execution = call(client, "GET", run_path + "/downloads/summary").json()
        for field in ("execution_seconds", "evaluation_seconds"):
            seconds[field] = execution.get(field)
        if run["state"] == "completed":
            edited, removed, structure = compare_cells(original, session.agent.dataset)
            comparison = call(client, "GET", run_path + "/downloads/quality").json()
            start = perf_counter()
            pdf = call(client, "GET", run_path + "/downloads/complete-pdf")
            seconds["complete_pdf_api"] = perf_counter() - start
            assert pdf.content.startswith(b"%PDF")
            start = perf_counter()
            workbook = call(client, "GET", run_path + "/downloads/xlsx-table")
            seconds["stored_excel_download_api"] = perf_counter() - start
            assert workbook.content.startswith(b"PK")
            with TemporaryDirectory(dir=workspace) as directory:
                start = perf_counter()
                export_dataset(session.agent.dataset, Path(directory) / "verified.xlsx")
                seconds["standard_excel_generation"] = perf_counter() - start
            audit_before = call(client, "GET", run_path + "/downloads/audit-full").json()
            duplicate = call(client, "POST", run_path + "/execute", json=confirmation).json()
            assert duplicate["id"] == run["id"] and duplicate["state"] == "completed"
            assert audit_before == call(client, "GET", run_path + "/downloads/audit-full").json()
    history = call(client, "GET", run_path + "/history").json()
    assert history["integrity_verified"] and dataset["metadata"]["fingerprint"] == source_digest
    assert source.read_bytes() == source_bytes
    assert (exact_profile.parent / ("source" + source.suffix)).read_bytes() == source_bytes
    seconds["total_observed"] = perf_counter() - started
    edits_expected = {(index, col, scalar(value)) for (index,col),value in case.edits.items()}
    edits_actual = {(index, col, value) for (index,col),value in edited.items()}
    return {
        "dataset":case.name,"rows":len(case.rows),"mode":mode,"planning_source":plan["planning_source"],
        "run_state":run["state"],"approvals_required":approval_count,
        "detection":score(case.findings,detection), "cell_correction":score(edits_expected,edits_actual),
        "duplicate_removal":score(case.removed,removed),"unnecessary_cell_edits":len(set(edited)-set(case.edits)),
        "incorrect_values_on_expected_cells":sum(key in case.edits and value != scalar(case.edits[key]) for key,value in edited.items()),
        "unexpected_structure":sorted(structure), "expected_detection_labels":sorted(case.findings,key=str),
        "missed_detection_labels":sorted(case.findings-detection,key=str),
        "unexpected_detection_labels":sorted(detection-case.findings,key=str),
        "planning":checks,"source_preserved":True,"audit_integrity":True,
        "quality":{"before":{key:value["score"] for key,value in profile["quality"].items()},
                   "overall_before":profile["overall_score"],
                   "after":comparison["quality_after"] if comparison else None,
                   "overall_after":comparison["overall_after"] if comparison else None,
                   **{key:len(comparison[key]) if comparison else None for key in ("resolved","remaining","introduced")}},
        "recorded_plan_phases_seconds":planning_phases,
        "recorded_execution_phases_seconds":execution_phases,
        "profile_phases_seconds":(state.get("job") or {}).get("seconds"),
        "timings_seconds":seconds,
    }


def memory_peak_mib():
    try:
        import psutil
        return psutil.Process().memory_info().peak_wset / (1024**2)
    except (ImportError, AttributeError):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--fixtures-only", action="store_true")
    args = parser.parse_args()
    output = args.output.resolve()
    if not output.is_relative_to((PROJECT_ROOT / "data").resolve()):
        parser.error("Use a new directory under project data/")
    output.mkdir(parents=True, exist_ok=False)
    inputs = output / "inputs"
    inputs.mkdir()
    cases = tuple(fixtures())
    for case in cases:
        write_fixture(inputs / case.name, case.headers, case.rows)
    if args.fixtures_only:
        return
    workspace = output / "workspace"
    authority = Catalog(workspace)
    token = authority.provision(WORKSPACE, "manager")
    results = []
    with TestClient(create_app(root=workspace, allow_live=False, allow_cloud=False),
                    headers={"Authorization":"Bearer " + token}) as client:
        for case in cases:
            modes = ("auto", "mock") if case.name == "sales-orders.csv" else ("auto",)
            for mode in modes:
                result = run_fixture(case, inputs / case.name, workspace, client, mode)
                results.append(result)
                print(json.dumps({key:result[key] for key in ("dataset","mode","run_state","detection","cell_correction",
                                  "duplicate_removal","planning")}), flush=True)
                (output / "results.json").write_text(json.dumps(results,indent=2),encoding="utf-8")
    totals = {}
    for mode in ("auto","mock"):
        totals[mode] = {}
        for metric in ("detection","cell_correction","duplicate_removal"):
            counts = Counter()
            for result in results:
                if result["mode"] == mode:
                    counts.update({key:result[metric][key] for key in ("tp","fp","fn")})
            totals[mode][metric] = summarize(counts["tp"], counts["fp"], counts["fn"])
    (output / "summary.json").write_text(json.dumps({"totals":totals,"peak_process_working_set_mib":memory_peak_mib(),
                                                      "external_requests":0},indent=2),encoding="utf-8")


if __name__ == "__main__":
    main()
