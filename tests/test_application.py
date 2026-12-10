"""Stage 7 HTTP authorization and end-to-end regression tests."""
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep
import json

from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook
import pytest

from apps.api import create_app
from data_cleaning_agent.application.catalog import Catalog
from data_cleaning_agent.planning.llm import FailureReason, ProviderError, StructuredReply


def auth(token):
    return {"Authorization": "Bearer " + token}


@pytest.fixture
def app(tmp_path):
    catalog = Catalog(tmp_path)
    keys = {name: auth(catalog.provision(workspace, role)) for name, workspace, role in (
        ("manager", "alpha", "manager"), ("operator", "alpha", "operator"),
        ("viewer", "alpha", "viewer"), ("other", "beta", "manager"),
    )}
    with TestClient(create_app(tmp_path), raise_server_exceptions=True) as client:
        yield client, keys, tmp_path


def upload(client, key, data, name="sample.csv"):
    return client.post("/datasets", params={"name": name}, content=data,
                       headers={**key, "Content-Type": "application/octet-stream"})


def wait(client, path, key):
    end = monotonic() + 15
    while monotonic() < end:
        response = client.get(path, headers=key)
        assert response.status_code == 200, response.text
        value = response.json()
        if value["state"] not in {"profiling", "planning", "executing", "evaluating"}:
            return value
        sleep(.04)
    pytest.fail("queued verification did not finish")


CSV = (b"id,status,note\n0001,Active,one\n0002,active,two\n0003,Pending,three\n"
       b"0004,Active,=2+3\n0005,Pending,five\n0006,Active,six\n0007,Pending,seven\n"
       b"0008,Active,eight\n0009,Pending,nine\n0010,Active,ten\n0011,Pending,eleven\n0012,Active,twelve\n")
CONFIG = {"config": {"semantic_overrides": {"status": "category"}}}


def profiled(client, key):
    response = upload(client, key, CSV)
    assert response.status_code == 201, response.text
    item = response.json()
    path = f"/datasets/{item['id']}"
    assert client.post(path + "/profile", json=CONFIG, headers=key).status_code == 202
    status = wait(client, path, key)
    assert status["state"] == "profile_ready", status
    profile = client.get(path + "/profile", headers=key, params={"limit": 100}).json()
    issue = next(issue for issue in profile["issues"] if issue["category"] == "category_representation")
    return item, issue


def plan(client, key, item, issue, mode="manual", confirm=False):
    payload = {"mode": mode, "confirm_live": confirm, "recipes": [
        {"id": "normalize-status", "issue_id": issue["id"], "tool": "map_categories", "columns": ["c2"],
         "parameters": {"mappings": {"active": "Active"}}}
    ]}
    response = client.post(f"/datasets/{item['id']}/plans", json=payload, headers=key)
    assert response.status_code == 202, response.text
    run = wait(client, f"/runs/{response.json()['id']}", key)
    assert run["state"] == "awaiting_approval", run
    return run


def test_auth_workspace_rules_and_api_contract(app):
    client, keys, _ = app
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/openapi.json").status_code == 200 and client.get("/docs").status_code == 200
    assert client.get("/datasets").status_code == 401
    assert client.get("/me", headers=auth("unrecognized")).status_code == 401
    item = upload(client, keys["manager"], CSV).json()
    path = f"/datasets/{item['id']}"
    assert client.get(path, headers=keys["viewer"]).status_code == 200
    assert client.get(path, headers=keys["other"]).status_code == 404
    assert client.post(path + "/profile", json=CONFIG, headers=keys["viewer"]).status_code == 403
    assert client.get("/datasets", headers=keys["other"]).json() == []
    assert client.get("/system/storage", headers=keys["manager"]).json()["sqlite"] == "available"


def test_upload_validation_and_preview_privacy(app):
    client, keys, _ = app
    key = keys["manager"]
    for name, data, status in (("../other.csv", CSV, 400), ("bad.exe", CSV, 415),
                               ("blank.csv", b"", 422), ("bad.csv", b"a,b\n1", 422),
                               ("bad.xlsx", b"not a workbook", 422)):
        assert upload(client, key, data, name).status_code == status
    oversize = client.post("/datasets?name=large.csv", content=b"a", headers={
        **key, "Content-Type": "application/octet-stream", "Content-Length": str(40 * 1024 * 1024),
    })
    assert oversize.status_code == 413
    item = upload(client, key, b"name,email\nSynthetic,x@example.test\nOther,y@example.test\n").json()
    preview = client.get(f"/datasets/{item['id']}/preview", headers=key, params={"offset": 1, "limit": 1})
    assert preview.json()["total"] == 2 and preview.json()["rows"][0]["values"] == ["[masked]", "[masked]"]
    assert "example.test" not in preview.text and "Other" not in preview.text
    response = client.post(f"/datasets/{item['id']}/profile", json={"config": {"unknown": "DO_NOT_ECHO"}}, headers=key)
    assert response.status_code == 422 and "DO_NOT_ECHO" not in response.text


def test_excel_worksheet_selection_preserves_source(app):
    client, keys, root = app
    book = Workbook()
    book.active.title = "First"
    book.active.append(["id", "id"])
    book.active.append(["0001", "x"])
    tab = book.create_sheet("Second")
    tab.append(["name"])
    tab.append(["Synthetic"])
    buffer = BytesIO()
    book.save(buffer)
    binary = buffer.getvalue()
    item = upload(client, keys["manager"], binary, "source.xlsx").json()
    assert item["sheets"] == ["First", "Second"]
    second = client.post(f"/datasets/{item['id']}/sheet", headers=keys["manager"], json={"index": 1}).json()
    assert second["id"] != item["id"] and second["metadata"]["sheet_index"] == 1
    assert second["metadata"]["fingerprint"] == item["metadata"]["fingerprint"]
    assert (root / "datasets" / item["id"] / "source.xlsx").read_bytes() == binary
    cols = client.get(f"/datasets/{item['id']}/preview", headers=keys["manager"]).json()["columns"]
    assert [c["id"] for c in cols] == ["c1", "c2"] and [c["name"] for c in cols] == ["id", "id"]


def test_layout_export_preserves_objects_and_reference_worksheets(app):
    from openpyxl.chart import BarChart, Reference
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.workbook.defined_name import DefinedName
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.table import Table, TableStyleInfo

    client, keys, root = app
    key = keys["manager"]
    workbook = Workbook()
    lookup = workbook.active
    lookup.title = "Published Rates"
    lookup.append(["Lookup key", "Rate"])
    lookup.append(["Asset A", 20])
    lookup.append(["Asset B", 35])
    sheet = workbook.create_sheet("Reviewed Assets")
    sheet.append(["Asset key", "Entered rate", "Calculated"])
    sheet.append(["Asset A", 99, "=B2*2"])
    sheet.append(["Asset B", 35, "='Published Rates'!B3"])
    sheet["A1"].font = Font(bold=True, color="FFFFFF")
    sheet["A1"].fill = PatternFill("solid", fgColor="226688")
    sheet["B2"].border = Border(bottom=Side(style="thin", color="000000"))
    sheet["B2"].alignment = Alignment(horizontal="right")
    sheet["B2"].number_format = '"$"#,##0.00'
    sheet.column_dimensions["A"].width = 32
    sheet.column_dimensions["C"].hidden = True
    sheet.row_dimensions[2].height = 24
    sheet.row_dimensions[3].hidden = True
    sheet.freeze_panes = "B2"
    sheet.auto_filter.ref = "A1:C3"
    table = Table(displayName="AssetRates", ref="A1:C3")
    table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
    sheet.add_table(table)
    sheet.conditional_formatting.add("B2:B3", CellIsRule(operator="greaterThan", formula=["50"]))
    validation = DataValidation(type="decimal", operator="greaterThan", formula1="0")
    sheet.add_data_validation(validation)
    validation.add("B2:B3")
    sheet.merge_cells("E1:F1")
    sheet["E1"] = "Published schedule"
    chart = BarChart()
    chart.add_data(Reference(sheet, min_col=2, min_row=1, max_row=3), titles_from_data=True)
    sheet.add_chart(chart, "H6")
    workbook.defined_names.add(DefinedName("LookupRates", attr_text="'Published Rates'!$A$1:$B$3"))
    hidden = workbook.create_sheet("Audit Reference")
    hidden.sheet_state = "veryHidden"
    hidden["A1"] = "=SUM('Published Rates'!B2:B3)"
    buffer = BytesIO()
    workbook.save(buffer)
    source = buffer.getvalue()

    item = client.post("/datasets", params={"name": "assets.xlsx", "sheet": 1}, content=source,
                       headers={**key, "Content-Type": "application/octet-stream"}).json()
    path = f"/datasets/{item['id']}"
    payload = {"reference_sheets": {"approved_rates": 0}, "config": {"rules": [
        {"kind": "accuracy", "column": "Entered rate", "reference": "approved_rates", "reference_column": "Rate",
         "reference_key": "Lookup key", "key_column": "Asset key"},
    ]}}
    assert client.post(path + "/profile", headers=key, json={**payload, "reference_sheets": {"bad": 1}}).status_code == 422
    assert client.post(path + "/profile", headers=key, json=payload).status_code == 202
    assert wait(client, path, key)["state"] == "profile_ready"
    profile = client.get(path + "/profile", headers=key, params={"limit": 100}).json()
    issue = next(issue for issue in profile["issues"] if issue["category"] == "rule_accuracy")
    recipe = {"id": "approved-rate", "issue_id": issue["id"], "tool": "reconcile_business_values", "columns": ["c2"],
              "parameters": {"basis": "Published worksheet rates are authoritative", "method": "reference",
                             "reference": "approved_rates", "reference_key": "Lookup key",
                             "reference_value": "Rate", "lookup_column": "c1"}}
    queued = client.post(path + "/plans", headers=key, json={"mode": "manual", "recipes": [recipe]})
    run_path = f"/runs/{queued.json()['id']}"
    run = wait(client, run_path, key)
    assert run["state"] == "awaiting_approval", run
    request = {"revision": run["revision"]}
    assert client.post(run_path + "/operations/approved-rate/review", headers=key,
                       json={**request, "decision": "approve"}).status_code == 200
    assert client.post(run_path + "/execute", headers=key, json={**request, "confirm": True}).status_code == 202
    assert wait(client, run_path, key)["state"] == "completed"
    options = client.get(run_path + "/export-options", headers=key).json()
    assert options["default_excel"] == "xlsx-layout" and options["layout_available"], options
    result = client.get(run_path + "/downloads/xlsx", headers=key)
    assert result.status_code == 200
    cleaned = load_workbook(BytesIO(result.content))
    original = load_workbook(BytesIO(source))
    assert cleaned.sheetnames == original.sheetnames
    left, right = original[sheet.title], cleaned[sheet.title]
    assert right["B2"].value == 20
    assert {(cell.coordinate, cell.value) for cell in left._cells.values() if cell.coordinate != "B2"} == {
        (cell.coordinate, cell.value) for cell in right._cells.values() if cell.coordinate != "B2"}
    for coordinate in ("A1", "B2"):
        assert left[coordinate]._style == right[coordinate]._style
    assert right.column_dimensions["A"].width == 32 and right.column_dimensions["C"].hidden
    assert right.row_dimensions[2].height == 24 and right.row_dimensions[3].hidden
    assert right.freeze_panes == "B2" and right.auto_filter.ref == "A1:C3"
    assert right.tables["AssetRates"].ref == "A1:C3" and right.tables["AssetRates"].tableStyleInfo.showRowStripes
    assert list(right.conditional_formatting)[0].sqref == list(left.conditional_formatting)[0].sqref
    assert str(right.data_validations.dataValidation[0].sqref) == "B2:B3"
    assert str(right.merged_cells) == "E1:F1" and len(right._charts) == 1
    assert right._charts[0].series[0].val.numRef.f == left._charts[0].series[0].val.numRef.f
    assert cleaned.defined_names["LookupRates"] == original.defined_names["LookupRates"]
    for untouched in (lookup.title, hidden.title):
        assert list(cleaned[untouched].values) == list(original[untouched].values)
        assert cleaned[untouched].sheet_state == original[untouched].sheet_state
    standard = client.get(run_path + "/downloads/xlsx-table", headers=key)
    generic = load_workbook(BytesIO(standard.content))
    assert generic.sheetnames == ["Cleaned"] and generic.active.column_dimensions["A"].width >= 13
    assert generic.active["A1"].font.bold and generic.active.freeze_panes == "A2"
    assert generic.active["C2"].data_type == "s"
    assert client.get(run_path + "/downloads/xlsx-layout", headers=keys["other"]).status_code == 404
    assert (root / "datasets" / item["id"] / "source.xlsx").read_bytes() == source


@pytest.mark.parametrize("dependent_formula", [False, True])
def test_layout_structural_cleanup_remaps_ranges_or_blocks_unsafe_dependencies(app, dependent_formula):
    from openpyxl.formatting.rule import CellIsRule
    from openpyxl.styles import PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    from openpyxl.worksheet.table import Table

    client, keys, root = app
    key = keys["manager"]
    book = Workbook()
    sheet = book.active
    sheet.title = "Stock"
    for row in (["Product", "Amount", "Unit Cost"], ["Parts", 10, 2], ["Parts", 10, 2], ["Tools", 25, 3]):
        sheet.append(row)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = "A1:C4"
    sheet.add_table(Table(displayName="StockTable", ref="A1:C4"))
    sheet.conditional_formatting.add("B2:B4", CellIsRule(operator="greaterThan", formula=["10"]))
    validation = DataValidation(type="whole", operator="greaterThan", formula1="0")
    sheet.add_data_validation(validation)
    validation.add("B2:B4")
    sheet["B4"].number_format = "0.00"
    sheet["B4"].fill = PatternFill("solid", fgColor="227755")
    sheet.row_dimensions[4].height = 37
    sheet.row_dimensions[4].hidden = True
    if dependent_formula:
        reference = book.create_sheet("Stock Summary")
        reference["A1"] = "=SUM(Stock!B2:B4)"
    buffer = BytesIO()
    book.save(buffer)
    binary = buffer.getvalue()
    item = upload(client, key, binary, "stock.xlsx").json()
    dataset_path = f"/datasets/{item['id']}"
    assert client.post(dataset_path + "/profile", headers=key, json={}).status_code == 202
    assert wait(client, dataset_path, key)["state"] == "profile_ready"
    profile = client.get(dataset_path + "/profile", headers=key, params={"limit": 100}).json()
    exact = next(issue for issue in profile["issues"] if issue["category"] == "exact_duplicate")
    recipes = [
        {"id": "remove-duplicates", "issue_id": exact["id"], "tool": "resolve_duplicates"},
        {"id": "stock-feature", "issue_id": "operator-feature", "tool": "derive_column",
         "columns": ["c2", "c3"], "depends_on": ["remove-duplicates"],
         "parameters": {"output": "Stock Value", "method": "multiply", "sources": ["c2", "c3"]}},
    ]
    run_id = client.post(dataset_path + "/plans", headers=key, json={"mode": "manual", "recipes": recipes}).json()["id"]
    run_path = f"/runs/{run_id}"
    run = wait(client, run_path, key)
    assert run["state"] == "awaiting_approval", run
    confirm = {"revision": run["revision"], "confirm": True}
    for operation in ("remove-duplicates", "stock-feature"):
        assert client.post(run_path + f"/operations/{operation}/review", headers=key,
                           json={"revision": run["revision"], "decision": "approve"}).status_code == 200
    assert client.post(run_path + "/execute", headers=key, json=confirm).status_code == 202
    assert wait(client, run_path, key)["state"] == "completed"
    availability = client.get(run_path + "/export-options", headers=key).json()
    assert availability["layout_available"] is not dependent_formula, availability
    primary = client.get(run_path + "/downloads/xlsx", headers=key)
    if dependent_formula:
        assert primary.status_code == 409 and "formulas" in availability["layout_reason"]
        assert client.get(run_path + "/downloads/xlsx-table", headers=key).status_code == 200
    else:
        actual = load_workbook(BytesIO(primary.content)).active
        assert list(actual.values) == [("Product", "Amount", "Unit Cost", "Stock Value"),
                                       ("Parts", 10, 2, 20), ("Tools", 25, 3, 75)]
        assert actual.tables["StockTable"].ref == actual.auto_filter.ref == "A1:C3"
        assert str(actual.data_validations.dataValidation[0].sqref) == "B2:B3"
        assert str(list(actual.conditional_formatting)[0].sqref) == "B2:B3"
        assert actual["B3"].fill.fgColor.rgb == "00227755" and actual["B3"].number_format == "0.00"
        assert actual.row_dimensions[3].hidden and actual.row_dimensions[3].height == 37
        assert actual.freeze_panes == "A2"
    assert (root / "datasets" / item["id"] / "source.xlsx").read_bytes() == binary


def test_layout_refuses_unsupported_package_parts(tmp_path):
    from zipfile import ZipFile

    from data_cleaning_agent.ingestion.loader import load_dataset
    from data_cleaning_agent.reporting.workbook_export import LayoutUnavailable, export_preserving_layout

    workbook = Workbook()
    workbook.active.append(["Code", "Status"])
    workbook.active.append(["A", "Ready"])
    source = tmp_path / "source.xlsx"
    workbook.save(source)
    with ZipFile(source, "a") as archive:
        archive.writestr("customXml/item1.xml", "<embedded/>")
    original = source.read_bytes()
    dataset = load_dataset(source)
    output = tmp_path / "layout.xlsx"
    with pytest.raises(LayoutUnavailable, match="unsupported embedded"):
        export_preserving_layout(source, dataset, dataset, output)
    assert not output.exists() and source.read_bytes() == original


def test_full_approval_execution_history_and_exports(app):
    client, keys, root = app
    manager, operator = keys["manager"], keys["operator"]
    item, issue = profiled(client, manager)
    row = plan(client, manager, item, issue)
    endpoint = f"/runs/{row['id']}"
    view = client.get(endpoint + "/plan", headers=manager).json()
    assert len(view["previews"]) == 1 and view["previews"][0]["changed_cells"] == 1
    assert '"token":' not in json.dumps(view) and "Active" not in json.dumps(view)
    confirmed = {"revision": row["revision"], "confirm": True}
    assert client.post(endpoint + "/execute", json=confirmed, headers=manager).status_code == 409
    assert client.post(endpoint + "/operations/normalize-status/review", json={
        "revision": row["revision"], "decision": "approve", "approver": "spoof",
    }, headers=operator).status_code == 422
    assert client.post(endpoint + "/operations/normalize-status/review", json={
        "revision": "0" * 64, "decision": "approve",
    }, headers=operator).status_code == 409
    assert client.post(endpoint + "/operations/normalize-status/review", json={
        "revision": row["revision"], "decision": "approve",
    }, headers=operator).status_code == 200
    assert client.post(endpoint + "/execute", json=confirmed, headers=manager).status_code == 202
    assert client.post(endpoint + "/execute", json=confirmed, headers=manager).status_code == 202
    final = wait(client, endpoint, manager)
    assert final["state"] == "completed", final
    history = client.get(endpoint + "/history", headers=manager).json()
    assert history["masked_changes"][0]["after"] == "[masked]" and history["integrity_verified"]
    assert history["approvals"][0]["principal"] == client.get("/me", headers=operator).json()["subject"]
    assert history["operations"][0]["origin"] == "deterministic"
    audit = client.get(endpoint + "/audit", headers=manager, params={"event": "approval_granted"}).json()
    assert audit["total"] == 1
    for kind in ("csv", "xlsx", "quality", "plan", "decisions", "changes", "audit", "summary", "profile"):
        assert client.get(endpoint + "/downloads/" + kind, headers=manager).status_code == 200
        assert client.get(endpoint + "/downloads/" + kind, headers=keys["other"]).status_code == 404
    text = client.get(endpoint + "/downloads/csv", headers=manager).content.decode("utf-8-sig")
    assert "0002,Active,two" in text and "'=2+3" in text
    book = load_workbook(BytesIO(client.get(endpoint + "/downloads/xlsx", headers=manager).content))
    assert book.active["C5"].data_type == "s"
    book.close()
    assert (root / "datasets" / item["id"] / "source.csv").read_bytes() == CSV
    assert client.post(endpoint + "/sync", headers=manager, json=confirmed).status_code == 403
    assert client.post(endpoint + "/rollback", headers=manager, json=confirmed).status_code == 200
    assert client.get(endpoint + "/downloads/csv", headers=manager).status_code == 409


def test_rejection_and_restart_interrupted(app):
    client, keys, root = app
    item, issue = profiled(client, keys["manager"])
    row = plan(client, keys["manager"], item, issue)
    path = f"/runs/{row['id']}"
    assert client.post(path + "/operations/normalize-status/review", headers=keys["manager"],
                       json={"revision": row["revision"], "decision": "reject"}).status_code == 200
    assert client.post(path + "/execute", headers=keys["manager"],
                       json={"revision": row["revision"], "confirm": True}).status_code == 409
    revised = plan(client, keys["manager"], item, issue)
    with TestClient(create_app(root)) as restarted:
        result = restarted.get(f"/runs/{revised['id']}", headers=keys["manager"]).json()
        assert result["state"] == "interrupted" and result["code"] == "restart_interrupted"
        assert restarted.get(f"/runs/{revised['id']}/history", headers=keys["manager"]).status_code == 200


def test_fresh_equivalent_plan_after_execution_and_restart(app):
    client, keys, root = app
    key = keys["manager"]
    item, issue = profiled(client, key)

    def execute(api, run):
        path = f"/runs/{run['id']}"
        payload = {"revision": run["revision"]}
        assert api.post(path + "/execute", headers=key, json={**payload, "confirm": True}).status_code == 409
        assert api.post(path + "/operations/normalize-status/review", headers=key,
                        json={**payload, "decision": "approve"}).status_code == 200
        with ThreadPoolExecutor(max_workers=2) as workers:
            codes = list(workers.map(lambda _: api.post(path + "/execute", headers=key,
                                                       json={**payload, "confirm": True}).status_code, range(2)))
        assert codes == [202, 202]
        assert wait(api, path, key)["state"] == "completed"
        assert api.get(path + "/audit", headers=key, params={"event": "execution_started"}).json()["total"] == 1
        for kind in ("csv", "xlsx", "quality", "decisions"):
            assert api.get(f"{path}/downloads/{kind}", headers=key).status_code == 200
        view = api.get(path + "/plan", headers=key).json()
        assert view["column_names"]["c2"] == "status"
        return view["execution_id"]

    old = plan(client, key, item, issue)
    old_id = execute(client, old)
    with TestClient(create_app(root)) as restarted:
        response = restarted.post(f"/runs/{old['id']}/execute", headers=key,
                                  json={"revision": old["revision"], "confirm": True})
        assert response.status_code == 202 and response.json()["state"] == "completed"
        revised = plan(restarted, key, item, issue)
        assert revised["revision"] != old["revision"]
        assert execute(restarted, revised) != old_id
    assert (root / "datasets" / item["id"] / "source.csv").read_bytes() == CSV


def test_low_risk_workbook_execution_failure_and_fresh_recovery(app, monkeypatch):
    from data_cleaning_agent.planning.agent import Agent

    client, keys, root = app
    key = keys["manager"]
    book = Workbook()
    book.active.append(["asset", "description"])
    for index in range(12):
        book.active.append([f"A{index:03}", f"  Synthetic part {index}  " if index == 1 else f"Part {index}"])
    binary = BytesIO()
    book.save(binary)
    source = binary.getvalue()
    item = upload(client, key, source, "assets.xlsx").json()
    dataset_path = f"/datasets/{item['id']}"
    assert client.post(dataset_path + "/profile", headers=key, json={}).status_code == 202
    assert wait(client, dataset_path, key)["state"] == "profile_ready"

    def preview():
        proposed = client.post(dataset_path + "/plans", headers=key, json={"mode": "auto"})
        assert proposed.status_code == 202
        path = f"/runs/{proposed.json()['id']}"
        run = wait(client, path, key)
        assert run["state"] == "preview_ready", run
        view = client.get(path + "/plan", headers=key).json()
        assert view["column_names"]["c2"] == "description" and not view["requests"]
        assert "Synthetic part" not in json.dumps(view)
        return path, {"revision": run["revision"], "confirm": True}

    first, request = preview()
    def fail(*args, **kwargs):
        raise RuntimeError("test worker failure")
    with monkeypatch.context() as mocked:
        mocked.setattr(Agent, "execute", fail)
        assert client.post(first + "/execute", headers=key, json=request).status_code == 202
        result = wait(client, first, key)
        assert (result["state"], result["code"]) == ("failed", "job_failed")
        assert client.get(first + "/downloads/xlsx", headers=key).status_code == 409
        assert client.get(first + "/audit", headers=key, params={"event": "execution_failed"}).json()["total"] == 1
    assert client.post(first + "/execute", headers=key, json=request).status_code == 409
    fresh, request = preview()
    original = Agent.execute
    started, resume = Event(), Event()

    def paused(agent, *args, **kwargs):
        started.set()
        assert resume.wait(8)
        return original(agent, *args, **kwargs)

    with monkeypatch.context() as mocked:
        mocked.setattr(Agent, "execute", paused)
        try:
            assert client.post(fresh + "/execute", headers=key, json=request).status_code == 202
            assert started.wait(5)
            for _ in range(3):
                poll = client.get(fresh, headers=key).json()
                assert poll["state"] == "executing" and poll["job"]["started_at"]
            assert client.post(fresh + "/execute", headers=key, json=request).status_code == 202
        finally:
            resume.set()
        assert wait(client, fresh, key)["state"] == "completed"
    output = client.get(fresh + "/downloads/xlsx", headers=key)
    assert output.status_code == 200
    cleaned = load_workbook(BytesIO(output.content))
    assert cleaned.active["B3"].value == "Synthetic part 1"
    cleaned.close()
    assert (root / "datasets" / item["id"] / "source.xlsx").read_bytes() == source


def test_duplicate_batches_continue_from_cleaned_revision(app):
    client, keys, root = app
    key = keys["manager"]
    data = ("asset,location\n" + "".join(f"A{i:04},Depot\n" * 2 for i in range(260)) + "A9999,Remote\n").encode()
    item = upload(client, key, data, "inventory.csv").json()
    dataset_path = f"/datasets/{item['id']}"
    assert client.post(dataset_path + "/profile", headers=key, json={}).status_code == 202
    assert wait(client, dataset_path, key)["state"] == "profile_ready"
    parent = None
    removals = []
    for expected in (250, 10):
        queued = client.post(dataset_path + "/plans", headers=key, json={"parent_run_id": parent}).json()
        path = f"/runs/{queued['id']}"
        current = wait(client, path, key)
        assert current["state"] == "awaiting_approval", current
        assert current["parent_run_id"] == parent
        if parent:
            assert current["working_profile_revision"] != current["profile_revision"]
        view = client.get(path + "/plan", headers=key).json()
        duplicate = next(value for value in view["findings"].values() if value["type"] == "exact_duplicate")
        assert duplicate["affected_records"] == (520 if not parent else 20)
        assert view["previews"][0]["removed_rows"] == expected
        confirm = {"revision": current["revision"], "confirm": True}
        assert client.post(path + "/execute", headers=key, json=confirm).status_code == 409
        for request in view["requests"]:
            operation = request["operation_id"]
            assert client.post(path + f"/operations/{operation}/review", headers=key,
                               json={"revision": current["revision"], "decision": "approve"}).status_code == 200
        assert client.post(path + "/execute", headers=key, json=confirm).status_code == 202
        assert wait(client, path, key)["state"] == "completed"
        post = client.get(path + "/findings", headers=key).json()
        assert any(row["type"] == "exact_duplicate" for row in post.values()) == bool(not parent)
        changes = client.get(path + "/downloads/changes", headers=key).json()
        removals.extend(int(change["row_id"].rsplit(":r", 1)[1]) for change in changes if change["kind"] == "row_removed")
        parent = current["id"]
    assert set(removals) == set(range(3, 522, 2)) and len(removals) == 260
    output = client.get(path + "/downloads/csv", headers=key).text
    assert len(output.splitlines()) == 262 and "A9999,Remote" in output
    assert (root / "datasets" / item["id"] / "source.csv").read_bytes() == data
    expected_pairs = set(range(2, 522))
    profile_path = root / "datasets" / item["id"] / "profile.json"
    profile = json.loads(profile_path.read_bytes())
    detected = {int(row.rsplit(":r", 1)[1]) for issue in profile["issues"] if issue["category"] == "exact_duplicate"
                for row in issue["affected_row_ids"]}
    finding_after = client.get(path + "/findings", headers=key).json()
    from data_cleaning_agent.reporting.cleaning_report import compare_reports
    from data_cleaning_agent.reporting.profile_report import ProfileReport

    final_profile = client.get(path + "/downloads/profile", headers=key).json()
    overall = compare_reports(ProfileReport.model_validate(profile), ProfileReport.model_validate(final_profile))
    print(json.dumps({"fixture": "inventory_csv", "detection": measures(expected_pairs, detected),
                      "correction": measures(set(range(3, 522, 2)), set(removals)),
                      "initial_findings": len(profile["issues"]), "final_findings": len(finding_after),
                      "resolved": len(overall.resolved), "remaining": len(overall.remaining),
                      "introduced": len(overall.introduced),
                      "duplicate_finding_resolved": True}))


def measures(expected, actual):
    tp, fp, fn = len(expected & actual), len(actual - expected), len(expected - actual)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": tp / (tp + fp),
            "recall": tp / (tp + fn), "f1": 2 * tp / (2 * tp + fp + fn)}


def test_labeled_workbook_business_and_text_derivation(app):
    client, keys, root = app
    key = keys["manager"]
    book = Workbook()
    book.active.append(["zone", "aisle", "locator", "locator_part", "units", "cost", "line_total", "inspection_date"])
    for number in range(1, 13):
        book.active.append(["West", "Cold", None if number == 2 else "West/Cold", None if number == 3 else "Cold",
                            number, 2, 999 if number == 4 else number * 2,
                            "12/31/2025" if number == 5 else "2025-12-30"])
    stream = BytesIO()
    book.save(stream)
    source = stream.getvalue()
    item = upload(client, key, source, "warehouse-inspections.xlsx").json()
    path = f"/datasets/{item['id']}"
    config = {"rules": [{"kind": "required", "column": "locator"}, {"kind": "required", "column": "locator_part"},
                        {"kind": "product", "column": "line_total", "other_column": "units", "factor_column": "cost"}]}
    assert client.post(path + "/profile", headers=key, json={"config": config}).status_code == 202
    assert wait(client, path, key)["state"] == "profile_ready"
    profile = json.loads((root / "datasets" / item["id"] / "profile.json").read_bytes())
    issues = {(row["category"], row["column_id"]): row for row in profile["issues"]}
    expected = {("rule_required", "c3", 3), ("rule_required", "c4", 4), ("rule_product", "c7", 5)}
    detected = {(kind, col, int(row.rsplit(":r", 1)[1])) for (kind, col), finding in issues.items()
                if kind in {"rule_required", "rule_product"} for row in finding["affected_row_ids"]}
    assert detected == expected
    strategies = [
        ("fill-locator", "rule_required", "c3", "reconcile_business_values",
         {"method": "join_text", "basis": "Warehouse location format", "operands": ["c1", "c2"], "separator": "/"}),
        ("fill-part", "rule_required", "c4", "reconcile_business_values",
         {"method": "split_text", "basis": "Warehouse location format", "operands": ["c3"], "separator": "/",
          "part_count": 2, "part_index": 1}),
        ("fix-total", "rule_product", "c7", "reconcile_business_values",
         {"method": "multiply", "basis": "Approved warehouse line total", "operands": ["c5", "c6"]}),
        ("fix-date", "date_formats", "c8", "normalize_dates", {"formats": ["%Y-%m-%d", "%m/%d/%Y"]}),
    ]
    recipes = [{"id": name, "issue_id": issues[kind, col]["issue_id"], "columns": [col], "tool": tool, "parameters": params}
               for name, kind, col, tool, params in strategies]
    response = client.post(path + "/plans", headers=key, json={"recipes": recipes})
    assert response.status_code == 202
    run_path = f"/runs/{response.json()['id']}"
    run = wait(client, run_path, key)
    assert run["state"] == "awaiting_approval", run
    view = client.get(run_path + "/plan", headers=key).json()
    assert len(view["findings"]) == len(profile["issues"])
    assert len(view["requests"]) == 4
    for request in view["requests"]:
        operation = request["operation_id"]
        assert client.post(run_path + f"/operations/{operation}/review", headers=key,
                           json={"revision": run["revision"], "decision": "approve"}).status_code == 200
    assert client.post(run_path + "/execute", headers=key,
                       json={"revision": run["revision"], "confirm": True}).status_code == 202
    assert wait(client, run_path, key)["state"] == "completed"
    changes = client.get(run_path + "/downloads/changes", headers=key).json()
    actual = {(change["column_id"], int(change["row_id"].rsplit(":r", 1)[1])) for change in changes}
    target = {("c3", 3), ("c4", 4), ("c7", 5), ("c8", 6)}
    assert actual == target
    exported = load_workbook(BytesIO(client.get(run_path + "/downloads/xlsx", headers=key).content))
    for cell, value in {"C3": "West/Cold", "D4": "Cold", "G5": 8, "H6": "2025-12-31"}.items():
        assert exported.active[cell].value == value
    exported.close()
    assert source == (root / "datasets" / item["id"] / "source.xlsx").read_bytes()
    comparison = client.get(run_path + "/downloads/quality", headers=key).json()
    print(json.dumps({"fixture": "warehouse_inspections_xlsx", "detection": measures(expected, detected),
                      "correction": measures(target, actual), "resolved": len(comparison["resolved"]),
                      "remaining": len(comparison["remaining"]), "introduced": len(comparison["introduced"])}))


def test_automatic_numeric_candidate_preserves_ambiguous_and_identifier_values(tmp_path):
    from data_cleaning_agent.application.service import ManualPlanner
    from data_cleaning_agent.cleaning.models import Approval
    from data_cleaning_agent.ingestion.loader import load_dataset
    from data_cleaning_agent.planning.agent import Agent
    from data_cleaning_agent.profiling.configuration import ProfilingConfig
    from data_cleaning_agent.profiling.engine import profile_dataset

    workbook = Workbook()
    workbook.active.append(["asset_id", "amount"])
    for row in [("0001", 8), ("0002", "12.5"), ("0003", "1.234"), ("0004", "009")]:
        workbook.active.append(row)
    source = tmp_path / "amounts.xlsx"
    workbook.save(source)
    dataset = load_dataset(source)
    config = ProfilingConfig(semantic_overrides={"asset_id": "identifier", "amount": "numeric"})
    agent = Agent(dataset, profile_dataset(dataset, config), None, config=config,
                  local_fallback=ManualPlanner(enhanced=True))
    preview = agent.propose()
    numeric = [item for item in preview.requests if item.preview.tool == "convert_numeric"]
    assert len(numeric) == 1 and numeric[0].preview.changed_cells == 1
    report = agent.execute(tuple(Approval(operation_id=item.operation_id, token=item.preview.token)
                                 for item in preview.requests))
    assert report.state.value == "completed"
    frame = agent.engine.snapshot().frame
    assert frame.at[1, "c2"] == 12.5
    assert list(frame["c2"])[2:] == ["1.234", "009"]
    assert list(frame["c1"]) == ["0001", "0002", "0003", "0004"]


def test_combined_plan_with_optional_feature_and_iteration_limit(app):
    client, keys, _ = app
    key = keys["manager"]
    data = b"team,hours,rate,total,note\nEast,2,3,90, urgent \nWest,4,3,12,ok\nNorth,3,2,6,yes\n"
    item = upload(client, key, data, "hr.csv").json()
    path = f"/datasets/{item['id']}"
    config = {"rules": [{"kind": "product", "column": "total", "other_column": "hours", "factor_column": "rate"}]}
    assert client.post(path + "/profile", headers=key, json={"config": config}).status_code == 202
    assert wait(client, path, key)["state"] == "profile_ready"
    findings = client.get(path + "/strategies", headers=key).json()
    product = next(row for row in findings.values() if row["type"] == "rule_product")
    recipes = [
        {"id": "total-fix", "issue_id": product["id"], "tool": "reconcile_business_values", "columns": ["c4"],
         "parameters": {"basis": "Contract rate times hours", "method": "multiply", "operands": ["c2", "c3"]}},
        {"id": "total-derived", "issue_id": "operator-feature", "tool": "derive_column", "columns": ["c4", "c2"],
         "depends_on": ["total-fix"], "parameters": {"output": "Total plus hours", "method": "add",
                                                    "sources": ["c4", "c2"]}},
    ]
    response = client.post(path + "/plans", headers=key, json={"recipes": recipes, "iteration_limit": 1})
    run_path = f"/runs/{response.json()['id']}"
    run = wait(client, run_path, key)
    assert run["state"] == "awaiting_approval", run
    view = client.get(run_path + "/plan", headers=key).json()
    assert {op["tool"] for op in view["plan"]} == {"reconcile_business_values", "derive_column", "normalize_text"}
    assert [op["id"] for op in view["plan"]].index("total-fix") < [op["id"] for op in view["plan"]].index("total-derived")
    assert view["findings"][product["id"]]["state"] == "awaiting_approval"
    assert client.post(run_path + "/execute", headers=key,
                       json={"revision": run["revision"], "confirm": True}).status_code == 409
    for request in view["requests"]:
        assert client.post(run_path + f"/operations/{request['operation_id']}/review", headers=key,
                           json={"revision": run["revision"], "decision": "approve"}).status_code == 200
    assert client.post(run_path + "/execute", headers=key,
                       json={"revision": run["revision"], "confirm": True}).status_code == 202
    assert wait(client, run_path, key)["state"] == "completed"
    result = client.get(run_path + "/downloads/csv", headers=key).text
    assert "East,2,3,6,urgent,8" in result
    assert "West,4,3,12,ok,16" in result
    assert client.get(run_path + "/downloads/quality", headers=key).json()["quality_excludes_new_features"]
    assert client.post(path + "/plans", headers=key, json={"parent_run_id": run["id"]}).status_code == 409


def test_rules_management_and_scope(app):
    client, keys, _ = app
    item, issue = profiled(client, keys["manager"])
    path = f"/datasets/{item['id']}/rules"
    rule = {"column": "c2", "issue": issue["id"], "mapping": {"active": "Active"}}
    assert client.post(path, headers=keys["operator"], json=rule).status_code == 403
    created = client.post(path, headers=keys["manager"], json=rule).json()
    assert created["state"] == "draft" and "parameters" not in created["spec"]
    endpoint = f"/rules/{created['rule_id']}/versions/1/state"
    assert client.post(endpoint, headers=keys["other"], json={"status": "approved"}).status_code == 409
    assert client.post(endpoint, headers=keys["manager"], json={"status": "approved"}).json()["state"] == "approved"
    assert len(client.get(path, headers=keys["viewer"]).json()["matches"]) == 1
    specification = {**created["spec"], "parameters": {"mappings": rule["mapping"]}}
    updated = client.post(f"/rules/{created['rule_id']}/versions", headers=keys["manager"],
                          json={"specification": specification}).json()
    assert updated["version"] == 2 and updated["state"] == "draft"
    assert client.post(endpoint, headers=keys["manager"], json={"status": "revoked"}).json()["state"] == "revoked"
    assert client.get(path, headers=keys["manager"]).json()["matches"] == []
    assert client.get("/rules", headers=keys["other"]).json() == []


def test_live_opt_in_and_fallback_using_stub_providers(tmp_path):
    catalog = Catalog(tmp_path)
    key = auth(catalog.provision("alpha", "manager"))
    class Unavailable:
        name, model = "gemini", "gemini-3.1-flash-lite"
        def generate_structured(self, *args, **kwargs):
            raise ProviderError(FailureReason.RATE_LIMIT, 429)
    class Backup:
        name, model = "groq", "openai/gpt-oss-20b"
        def generate_structured(self, prompt, schema, *, max_tokens):
            assert "Active" not in prompt and "Bearer" not in prompt
            options = json.loads(prompt.split("\n", 1)[1])["candidates"]
            candidate = next(item["candidate"] for item in options if item["tool"] == "map_categories")
            return StructuredReply(json.dumps({"decisions": [{"candidate": candidate, "decision": "recommend",
                "rationale": "trusted_context", "uncertainty": "low"}]}))
    calls = []
    def factory():
        calls.append(True)
        return (Unavailable(), Backup()), []
    with TestClient(create_app(tmp_path, allow_live=True, live_factory=factory)) as client:
        item, issue = profiled(client, key)
        assert client.post(f"/datasets/{item['id']}/plans", json={"mode": "live"}, headers=key).status_code == 403
        client.get("/system/providers", headers=key)
        assert not calls
        result = plan(client, key, item, issue, mode="live", confirm=True)
        report = client.get(f"/runs/{result['id']}/plan", headers=key).json()
        assert [attempt["status"] for attempt in report["attempts"]] == ["rate_limit", "accepted"]
        assert report["decisions"][0]["provider"] == "groq" and len(calls) == 1


def test_streamlit_renders_sign_in_without_contacting_backend():
    from streamlit.testing.v1 import AppTest
    from data_cleaning_agent.config import PROJECT_ROOT

    page = AppTest.from_file(str(PROJECT_ROOT / "apps" / "dashboard.py")).run()
    assert not page.exception
    assert page.title[0].value == "Explainable Data Cleaning"
    assert page.text_input[0].label == "Local access token"


def test_dataset_scoping_archive_and_profile_reuse(app):
    client, keys, _ = app
    key = keys["manager"]
    people, people_issue = profiled(client, key)
    book = Workbook()
    book.active.append(("asset", "status", "location"))
    for i in range(16):
        book.active.append((f"M{i:03}", "active" if i == 1 else "Active" if i % 2 else "Pending", "Depot"))
    blob = BytesIO()
    book.save(blob)
    assets = upload(client, key, blob.getvalue(), "assets.xlsx").json()
    path = f"/datasets/{assets['id']}"
    client.post(path + "/profile", json=CONFIG, headers=key).raise_for_status()
    before = wait(client, path, key)
    assert client.post(path + "/profile", json=CONFIG, headers=key).json()["profile_revision"] == before["profile_revision"]
    people_run = plan(client, key, people, people_issue, mode="mock")
    issue = next(item for item in client.get(path + "/profile", headers=key, params={"limit": 100}).json()["issues"]
                 if item["category"] == "category_representation")
    assets_run = plan(client, key, assets, issue, mode="auto")
    assert assets_run["profile_revision"] == before["profile_revision"]
    assert assets_run["source_fingerprint"] == assets["metadata"]["fingerprint"]
    assert client.get("/runs", headers=key, params={"dataset_id": people["id"], "history": False}).json() == []
    assert [item["id"] for item in client.get("/runs", headers=key, params={"dataset_id": people["id"]}).json()] == [people_run["id"]]
    assert [item["id"] for item in client.get("/runs", headers=key, params={"dataset_id": assets["id"], "history": False}).json()] == [assets_run["id"]]
    run_path = f"/runs/{assets_run['id']}"
    wrong = {"dataset_id": people["id"]}
    for route in ("plan", "approvals", "history", "audit", "validation", "downloads/csv"):
        assert client.get(f"{run_path}/{route}", params=wrong, headers=key).status_code == 404
    approval = {"revision": assets_run["revision"], "decision": "approve"}
    assert client.post(run_path + "/operations/normalize-status/review", params=wrong, headers=key, json=approval).status_code == 404
    view = client.get(run_path, headers=key).json()
    assert "generating_dry_run" in view["job"]["seconds"]
    scoped = {"dataset_id": assets["id"]}
    client.post(run_path + "/operations/normalize-status/review", params=scoped, headers=key,
                json=approval).raise_for_status()
    client.post(run_path + "/execute", params=scoped, headers=key,
                json={"revision": assets_run["revision"], "confirm": True}).raise_for_status()
    assert wait(client, run_path, key)["state"] == "completed"
    export = client.get(run_path + "/downloads/csv", params=scoped, headers=key)
    assert "M001,Active,Depot" in export.content.decode("utf-8-sig")
    history = client.get(run_path + "/history", params=scoped, headers=key).json()
    comparison = client.get(run_path + "/downloads/quality", params=scoped, headers=key).json()
    assert history["run"]["dataset_id"] == assets["id"]
    assert comparison["resolved"] and comparison["quality_after"]["accuracy"] is None


def test_automatic_planning_preserves_consent_and_has_local_backup(tmp_path):
    key = auth(Catalog(tmp_path).provision("alpha", "manager"))
    observed = []

    class Failed:
        def __init__(self, name):
            self.name = self.model = name

        def generate_structured(self, *args, **kwargs):
            observed.append(self.name)
            raise ProviderError(FailureReason.RATE_LIMIT, 429)

    with TestClient(create_app(tmp_path, allow_live=True, live_factory=lambda: ((Failed("gemini"), Failed("groq")), []))) as client:
        item, issue = profiled(client, key)
        local = plan(client, key, item, issue, mode="auto")
        local_path = f"/runs/{local['id']}"
        assert client.get(local_path + "/plan", headers=key).json()["planning_source"] == "deterministic"
        assert observed == []
        client.post(local_path + "/operations/normalize-status/review",
                    json={"revision": local["revision"], "decision": "reject"}, headers=key).raise_for_status()
        fallback = plan(client, key, item, issue, mode="auto", confirm=True)
        view = client.get(f"/runs/{fallback['id']}/plan", headers=key).json()
        assert observed == ["gemini", "groq"]
        assert view["planning_source"] == "local_fallback" and view["generation_requests"] == 2
