"""Exercise the running loopback application with existing synthetic fixtures."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
import os
from pathlib import Path
from time import perf_counter, sleep

import httpx
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from data_cleaning_agent.cleaning.cli import _path
from data_cleaning_agent.config import PROJECT_ROOT

BASE = os.environ.get("CLEANING_API_URL", "http://127.0.0.1:8000")
UI = os.environ.get("CLEANING_UI_URL", "http://127.0.0.1:8501")


def json_call(client, method, path, **kwargs):
    response = client.request(method, path, **kwargs)
    if response.is_error:
        raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
    return response.json()


def upload(client, path):
    return json_call(client, "POST", "/datasets", params={"name": path.name},
                     content=path.read_bytes(), headers={"Content-Type": "application/octet-stream"})


def wait(client, path):
    start = perf_counter()
    while perf_counter() - start < 180:
        status = json_call(client, "GET", path)
        if status["state"] not in {"profiling", "planning", "executing", "evaluating"}:
            return status
        sleep(.25)
    raise RuntimeError("Local job exceeded the verification wait budget.")


def profile(client, directory, name, *, use_reference=False):
    origin = directory / f"{name}.csv"
    before = sha256(origin.read_bytes()).hexdigest()
    started = perf_counter()
    item = upload(client, origin)
    upload_seconds = perf_counter() - started
    endpoint = f"/datasets/{item['id']}"
    references = {}
    config = {}
    if use_reference:
        reference = upload(client, directory / f"{name}_reference.csv")
        references["verified"] = reference["id"]
        config = json.loads((directory / f"{name}_config.json").read_text(encoding="utf-8"))
    started = perf_counter()
    json_call(client, "POST", endpoint + "/profile", json={"config": config, "references": references})
    state = wait(client, endpoint)
    profile_seconds = perf_counter() - started
    if state["state"] != "profile_ready":
        raise RuntimeError(f"Profiling failed: {state['code']}")
    started = perf_counter()
    total = item["metadata"]["rows"]
    page = json_call(client, "GET", endpoint + "/preview", params={"offset": total - 5, "limit": 5})
    preview_seconds = perf_counter() - started
    assert len(page["rows"]) == 5 and page["total"] == total
    assert page["rows"][-1]["id"].endswith(f":r{total + 1}")
    assert all(value in {"[masked]", None} for row in page["rows"] for value in row["values"])
    started = perf_counter()
    profile = json_call(client, "GET", endpoint + "/profile", params={"limit": 100})
    findings_seconds = perf_counter() - started
    stats = {"rows": total, "columns": item["metadata"]["columns"], "findings": profile["findings"],
             "upload_seconds": round(upload_seconds, 3), "profile_job_seconds": round(profile_seconds, 3),
             "last_page_seconds": round(preview_seconds, 3), "report_page_seconds": round(findings_seconds, 3),
             "last_page_rows": 5, "source_preserved": before == item["metadata"]["fingerprint"] == sha256(origin.read_bytes()).hexdigest()}
    return item, profile, stats


def review_in_dashboard(run_id, requests, dataset_id):
    """Click reviews and execution explicitly on the local synthetic fixture."""
    app = AppTest.from_file(str(PROJECT_ROOT / "apps" / "dashboard.py"), default_timeout=60).run()
    assert not app.exception and not app.text_input
    app.sidebar.radio[0].set_value("Cleaning Workspace").run()
    app.selectbox(key="active_dataset_widget").set_value(dataset_id).run()
    execute_button = lambda: next(item for item in app.button if item.label == "Execute Cleaning")
    assert execute_button().disabled
    for item in requests:
        operation = item["operation_id"]
        app.selectbox(key=f"operations-{run_id}").set_value(operation).run()
        app.button(key=f"approve-{operation}").click().run()
        assert not app.exception and not app.error
    next(widget for widget in app.checkbox if widget.label == "Execute this exact reviewed plan on a working copy").check().run()
    execute_button().click().run()
    assert not app.exception and not app.error


def clean(client, item, profile, output, *, dashboard_review=False):
    endpoint = f"/datasets/{item['id']}"
    def issue(category):
        return next(record for record in profile["issues"] if record["category"] == category)
    row = json_call(client, "GET", endpoint + "/preview", params={"offset": 26, "limit": 1})["rows"][0]["id"]
    recipes = [
        {"id": "category-case", "issue_id": issue("category_representation")["id"], "tool": "map_categories",
         "columns": ["c4"], "parameters": {"mappings": {"active": "Active"}}},
        {"id": "exact", "issue_id": issue("exact_duplicate")["id"], "tool": "resolve_duplicates"},
        {"id": "verified-status", "issue_id": issue("rule_accuracy")["id"], "tool": "reconcile_business_values",
         "columns": ["c4"], "rows": [row], "parameters": {"method": "reference", "reference": "verified",
             "lookup_column": "c1", "reference_key": "lookup_id", "reference_value": "verified_status",
             "basis": "Synthetic verified status is authoritative."}},
    ]
    start = perf_counter()
    queued = json_call(client, "POST", endpoint + "/plans", json={"mode": "auto", "recipes": recipes})
    path = f"/runs/{queued['id']}"
    ready = wait(client, path)
    plan_seconds = perf_counter() - start
    assert ready["state"] == "awaiting_approval", ready
    preview = json_call(client, "GET", path + "/plan")
    assert preview["planning_source"] == "deterministic" and preview["previews"] and '"token":' not in json.dumps(preview)
    confirmation = {"revision": ready["revision"], "confirm": True}
    assert client.post(path + "/execute", json=confirmation).status_code == 409
    if dashboard_review:
        review_in_dashboard(ready["id"], preview["requests"], item["id"])
        start = perf_counter()
    else:
        for request in preview["requests"]:
            json_call(client, "POST", path + f"/operations/{request['operation_id']}/review",
                      json={"revision": ready["revision"], "decision": "approve"})
        start = perf_counter()
        json_call(client, "POST", path + "/execute", json=confirmation)
    complete = wait(client, path)
    execution_seconds = perf_counter() - start
    assert complete["state"] == "completed", complete
    history = json_call(client, "GET", path + "/history")
    assert history["integrity_verified"] and history["masked_changes"] and history["validation"][0]["status"] == "complete"
    assert all(change["before"] == change["after"] == "[masked]" for change in history["masked_changes"])
    formats = {"csv": "cleaned.csv", "xlsx": "cleaned.xlsx", "quality": "quality.json", "plan": "plan.json",
               "decisions": "decisions.json", "changes": "changes.json", "audit": "audit.json",
               "summary": "summary.json", "profile": "profile.json"}
    sizes = {}
    for kind, filename in formats.items():
        response = client.get(path + "/downloads/" + kind)
        response.raise_for_status()
        with (output / filename).open("xb") as stream:
            stream.write(response.content)
        sizes[kind] = len(response.content)
    with (output / "cleaned.csv").open(encoding="utf-8-sig", newline="") as stream:
        csv_rows = sum(1 for _ in csv.reader(stream)) - 1
    workbook = load_workbook(output / "cleaned.xlsx", read_only=True)
    xlsx_rows = sum(1 for _ in workbook.active.values) - 1
    workbook.close()
    assert csv_rows == xlsx_rows and csv_rows < item["metadata"]["rows"]
    draft = json_call(client, "POST", endpoint + "/rules", json={"column": "c4", "issue": issue("category_representation")["id"],
                                                               "mapping": {"active": "Active"}})
    quality = json.loads((output / "quality.json").read_text(encoding="utf-8"))
    return {"run_id": ready["id"], "dataset_id": item["id"], "approvals": len(preview["requests"]),
            "operations": dict(Counter(item["status"] for item in json_call(client, "GET", path + "/downloads/summary")["execution"]["operations"])),
            "planning_seconds": round(plan_seconds, 3),
            "execution_and_export_seconds": round(execution_seconds, 3) if not dashboard_review else None,
            "dashboard_review": dashboard_review,
            "rows_exported": csv_rows, "masked_changes": len(history["masked_changes"]),
            "overall_before": quality["overall_before"], "overall_after": quality["overall_after"],
            "resolved": len(quality["resolved"]), "remaining": len(quality["remaining"]),
            "introduced": len(quality["introduced"]), "download_bytes": sizes, "rule_id": draft["rule_id"]}


def verify_streamlit(token, result, client):
    from apps import ui_client
    from apps.design import PAGES
    # AppTest exercises actual widgets using the running FastAPI instance.
    app = AppTest.from_file(str(PROJECT_ROOT / "apps" / "dashboard.py"), default_timeout=60).run()
    assert not app.exception
    if ui_client.local_mode():
        assert all(widget.label != "Local access token" for widget in app.text_input)
        assert all(widget.label != "Sign in" for widget in app.button)
        assert app.title[0].value == "Overview Dashboard"
    else:
        assert app.text_input
        app.text_input[0].set_value(token)
        app.button[0].click().run()
    assert not app.exception and not app.error
    charts = {}
    for name in PAGES:
        app.sidebar.radio[0].set_value(name).run()
        assert not app.exception and not app.error, (name, [str(item.value) for item in app.error])
        if name == "Data Quality Analysis":
            app.selectbox(key="active_dataset_widget").set_value(result["dataset_id"]).run()
        if name == "Agent Memory":
            next(element for element in app.checkbox if element.label == "Confirm this separate reusable-rule decision").check().run()
            next(element for element in app.button if element.label == "Apply rule action").click().run()
            records = json_call(client, "GET", "/rules")
            assert any(item["rule_id"] == result["rule_id"] and item["state"] == "approved" for item in records)
        assert not app.exception and not app.error, name
        charts[name] = len(app.get("plotly_chart"))
    assert charts["Overview Dashboard"] >= 3 and charts["Data Quality Analysis"] >= 4
    return charts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--inputs", default="data/stage3-verified")
    parser.add_argument("--output", required=True)
    parser.add_argument("--local-session", action="store_true")
    parser.add_argument("--employees-only", action="store_true")
    args = parser.parse_args()
    token = _path(args.token_file).read_text(encoding="utf-8-sig").strip()
    if args.local_session:
        token = json.loads(token)["token"]
    directory = _path(args.inputs)
    output = _path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    httpx.get(UI + "/_stcore/health", timeout=10, trust_env=False).raise_for_status()
    with httpx.Client(base_url=BASE, timeout=60, trust_env=False,
                      headers={"Authorization": f"Bearer {token}"}) as client:
        json_call(client, "GET", "/health")
        client.get("/docs").raise_for_status()
        item, findings, sample = profile(client, directory, "employees", use_reference=True)
        results = clean(client, item, findings, output, dashboard_review=args.local_session)
        charts = verify_streamlit(token, results, client)
        workbook = load_workbook(output / "cleaned.xlsx")
        tab = workbook.create_sheet("Worksheet check")
        tab.append(["label", "status"])
        tab.append(["S001", "Active"])
        excel = output / "worksheet-check.xlsx"
        workbook.save(excel)
        workbook.close()
        excel_item = upload(client, excel)
        second_sheet = json_call(client, "POST", f"/datasets/{excel_item['id']}/sheet", json={"index": 1})
        assert excel_item["metadata"]["fingerprint"] == second_sheet["metadata"]["fingerprint"] == sha256(excel.read_bytes()).hexdigest()
        assert second_sheet["metadata"]["rows"] == 1 and second_sheet["metadata"]["columns"] == 2
        benchmarks = [sample]
        for name in (() if args.employees_only else ("transactions", "performance")):
            _, _, measurement = profile(client, directory, name)
            benchmarks.append(measurement)
    result = {"api": BASE, "streamlit": UI, "workflow": results, "ui_plotly_charts": charts,
              "api_benchmarks": benchmarks, "external_requests": 0,
              "direct_dashboard_access": args.local_session,
              "excel_worksheets": excel_item["sheets"], "selected_excel_rows": second_sheet["metadata"]["rows"]}
    with (output / "verification.json").open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
