"""Measure a synthetic CSV workflow against a running loopback demo."""
import argparse
import json
from time import perf_counter, sleep
from urllib.parse import urlsplit

import httpx


def benchmark(origin: str, rows: int) -> dict:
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
        deadline = perf_counter() + 30
        while perf_counter() < deadline:
            result = request("GET", path).json()
            if result["state"] in state:
                return result
            if result["state"] not in active:
                raise RuntimeError(f"Unexpected job state: {result['state']}")
            sleep(0.25)
        raise TimeoutError("Demo job did not finish within 30 seconds.")

    content = ["id," + ",".join(f"measure_{col}" for col in range(11))]
    content.extend(f"{index}," + ",".join(str((index + col) % 29) for col in range(11)) for index in range(rows - 1))
    content.append(content[1])
    with httpx.Client(base_url=origin, headers=headers, timeout=40, trust_env=False) as client:
        session = request("POST", "/session")
        # Chrome permits Secure cookies on loopback HTTP. httpx needs an
        # explicit Cookie header for this loopback-only benchmark.
        cookie = session.cookies.get("__Host-dataclean-demo")
        if not cookie:
            raise RuntimeError("The fresh demo did not issue a session cookie.")
        client.headers["Cookie"] = f"__Host-dataclean-demo={cookie}"
        dataset = measure("upload", lambda: request("POST", "/datasets?name=synthetic.csv",
                          content=("\n".join(content) + "\n").encode(),
                          headers={"Content-Type": "application/octet-stream"}).json())
        route = "/datasets/" + dataset["id"]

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
        return {"rows": rows, "columns": 12, "operations": len(evidence["plan"]), "seconds": times,
                "execution_phases": completed.get("job", {}).get("seconds", {}),
                "pdf_bytes": len(pdf.content), "xlsx_bytes": len(excel.content)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:4173")
    args = parser.parse_args()
    endpoint = urlsplit(args.origin)
    if endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or not endpoint.port or endpoint.path:
        parser.error("Use a loopback HTTP origin with an explicit port.")
    for size in (20, 300, 300):
        print(json.dumps(benchmark(args.origin, size)), flush=True)
