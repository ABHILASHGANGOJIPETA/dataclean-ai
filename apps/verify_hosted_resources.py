"""Measure synthetic CSV and XLSX workflows against a running loopback demo."""
import argparse
from io import BytesIO, StringIO
import csv
import json
from time import perf_counter, sleep
from urllib.parse import urlsplit

import httpx
from openpyxl import Workbook


def fixture(rows: int, columns: int, sheets: int, text_width: int = 0) -> tuple[str, bytes]:
    def record(index):
        values = [(index + col) % 29 for col in range(columns - 2)]
        if text_width:
            values = [f"V{index:05d}-{col:02d}".ljust(text_width, "x") for col in range(columns - 2)]
        return [f"P{index:05d}", f"Synthetic product {index}", *values]

    def records():
        yield ["sku", "description", *(f"measure_{col}" for col in range(columns - 2))]
        for index in range(rows - 1):
            yield record(index)
        yield record(0)

    if sheets:
        workbook = Workbook(write_only=True)
        for index in range(sheets):
            sheet = workbook.create_sheet(f"Sheet {index + 1}")
            for record in records():
                sheet.append(record)
        target = BytesIO()
        workbook.save(target)
        return "synthetic.xlsx", target.getvalue()
    target = StringIO()
    csv.writer(target).writerows(records())
    return "synthetic.csv", target.getvalue().encode()


def benchmark(origin: str, rows: int, columns: int = 12, sheets: int = 0, text_width: int = 0) -> dict:
    headers = {"X-DataClean-Client": "workspace", "Origin": origin}
    times = {}

    def request(method, path, **kwargs):
        response = client.request(method, "/api" + path, **kwargs)
        if response.is_error:
            raise RuntimeError(f"{method} {path} returned {response.status_code}: {response.text}")
        return response

    def measure(label, call):
        started = perf_counter()
        result = call()
        times[label] = round(perf_counter() - started, 3)
        return result

    def terminal(path, state, active):
        deadline = perf_counter() + 95
        while perf_counter() < deadline:
            result = request("GET", path).json()
            if result["state"] in state:
                return result
            if result["state"] not in active:
                raise RuntimeError(f"Unexpected job state: {result['state']}")
            sleep(1)
        raise TimeoutError("Demo job did not finish within 95 seconds.")

    name, content = fixture(rows, columns, sheets, text_width)
    with httpx.Client(base_url=origin, headers=headers, timeout=95, trust_env=False) as client:
        session = request("POST", "/session")
        # Chrome permits Secure cookies on loopback HTTP. httpx needs an
        # explicit Cookie header for this loopback-only benchmark.
        cookie = session.cookies.get("__Host-dataclean-demo")
        if not cookie:
            raise RuntimeError("The fresh demo did not issue a session cookie.")
        client.headers["Cookie"] = f"__Host-dataclean-demo={cookie}"
        upload = measure("upload", lambda: client.post("/api/datasets", params={"name": name}, content=content,
                         headers={"Content-Type": "application/octet-stream"}))
        result = {"rows": rows, "columns": columns, "sheets": sheets, "input_bytes": len(content),
                  "upload_status": upload.status_code, "seconds": times}
        if upload.is_error:
            return {**result, "error": upload.json()["error"]["code"]}
        dataset = upload.json()
        route = "/datasets/" + dataset["id"]
        measure("first_preview", lambda: request("GET", route + "/preview?limit=25"))
        measure("next_preview", lambda: request("GET", route + "/preview?offset=25&limit=25"))

        def profile():
            request("POST", route + "/profile", json={})
            terminal(route, {"profile_ready"}, {"queued", "profiling"})

        def plan():
            run = request("POST", route + "/plans", json={"mode": "manual"}).json()
            path = "/runs/" + run["id"]
            terminal(path, {"preview_ready", "awaiting_approval"}, {"queued", "planning"})
            return path, request("GET", path + "/plan").json()

        def execute():
            for approval in evidence["requests"]:
                request("POST", runpath + "/operations/" + approval["operation_id"] + "/review",
                        json={"revision": revision, "decision": "approve"})
            request("POST", runpath + "/execute", json={"revision": revision, "confirm": True})
            return terminal(runpath, {"completed"}, {"queued", "executing", "evaluating"})

        measure("profile", profile)
        runpath, evidence = measure("plan_and_preview", plan)
        revision = request("GET", runpath).json()["revision"]
        completed = measure("review_execute_validate", execute)
        pdf = measure("consolidated_pdf", lambda: request("GET", runpath + "/downloads/complete-pdf"))
        excel = measure("standard_xlsx", lambda: request("GET", runpath + "/downloads/xlsx-table"))
        layout = (measure("original_layout", lambda: request("GET", runpath + "/downloads/xlsx-layout"))
                  if sheets else None)
        validation = request("GET", runpath + "/validation").json()
        return {**result, "operations": len(evidence["plan"]), "validation_records": len(validation["validation"]),
                "execution_phases": completed.get("job", {}).get("seconds", {}),
                "pdf_bytes": len(pdf.content), "xlsx_bytes": len(excel.content),
                "layout_bytes": len(layout.content) if layout is not None else None}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:4173")
    parser.add_argument("--case", action="append", nargs=3, type=int, metavar=("ROWS", "COLUMNS", "XLSX_SHEETS"))
    args = parser.parse_args()
    endpoint = urlsplit(args.origin)
    if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port or endpoint.path:
        parser.error("Use a loopback HTTP origin with an explicit port.")
    for case in args.case or [(20, 12, 0), (300, 12, 0), (300, 12, 0)]:
        print(json.dumps(benchmark(args.origin, *case)), flush=True)
