"""Authenticated business reports and machine-readable compatibility."""
from datetime import datetime, timezone
from io import BytesIO

from openpyxl import load_workbook
from pypdf import PdfReader

from data_cleaning_agent.reporting.business_report import TITLES, ReportEvidence, export_changes_xlsx, render_pdf
from test_application import app, plan, profiled, wait


def pdf_text(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    return "\n".join(page.extract_text() for page in PdfReader(BytesIO(response.content)).pages)


def test_report_availability_scope_metrics_and_legacy_json(app):
    client, keys, _ = app
    key = keys["manager"]
    item, issue = profiled(client, key)
    dataset = item["id"]
    path = f"/datasets/{dataset}/downloads/profile-pdf"
    preview = pdf_text(client.get(path, headers=key))
    assert dataset[:12] in preview and "Run N/A" in preview and "Column statistics" in preview
    assert client.get(path, headers=keys["other"]).status_code == 404

    run = plan(client, key, item, issue)
    base = f"/runs/{run['id']}"
    options = client.get(base + "/report-options", headers=key).json()["reports"]
    assert options["plan-pdf"]["available"]
    assert not options["quality-pdf"]["available"]
    assert options["quality-pdf"]["reason"]
    assert client.get(base + "/downloads/quality-pdf", headers=key).status_code == 409
    pending = pdf_text(client.get(base + "/downloads/plan-pdf", headers=key))
    assert "Deterministic local rules" in pending and "Individual approval" in pending
    assert client.get(base + "/downloads/plan-pdf", headers=keys["other"]).status_code == 404
    result = client.post(base + "/operations/normalize-status/review", headers=key,
                         json={"revision": run["revision"], "decision": "approve"})
    assert result.status_code == 200
    assert client.post(base + "/execute", headers=key,
                       json={"revision": run["revision"], "confirm": True}).status_code == 202
    assert wait(client, base, key)["state"] == "completed"
    other, _ = profiled(client, key)
    assert client.get(base + "/downloads/complete-pdf", headers=key,
                      params={"dataset_id": other["id"]}).status_code == 404
    documents = {}
    for kind, title in TITLES.items():
        result = client.get(base + "/downloads/" + kind, headers=key, params={"dataset_id": dataset})
        document = pdf_text(result)
        documents[kind] = document
        assert title in " ".join(document.split())
        assert run["id"][:12] in document and dataset[:12] in document
        assert "Page 1" in document and "Executive summary" in document
        assert "eleven" not in document and "0004" not in document and "=2+3" not in document
    assert "N/A" in documents["quality-pdf"]
    assert "1 corrected cell and 0 removed records" in documents["quality-pdf"]
    assert "[masked]" in documents["decisions-pdf"]
    assert "Verified" in documents["audit-pdf"] and "Approval time (UTC)" in documents["audit-pdf"]
    assert "business recommendations" in documents["complete-pdf"].lower()

    for kind in ("profile", "quality", "plan", "decisions", "changes", "audit", "summary", "findings", "audit-full"):
        technical = client.get(base + "/downloads/" + kind, headers=key)
        assert technical.status_code == 200, kind
        assert technical.json() is not None
    workbook_response = client.get(base + "/downloads/changes-xlsx", headers=key)
    workbook = load_workbook(BytesIO(workbook_response.content))
    assert workbook["Run details"]["B1"].value == dataset
    assert workbook["Run details"]["B2"].value == run["id"]
    assert workbook["Masked changes"].freeze_panes == "A2"
    row = list(workbook["Masked changes"].values)[1]
    assert row[2:7] == (3, "Column 2", "Cell", "[masked]", "[masked]")
    workbook.close()


def test_summary_pagination_and_large_complete_masked_workbook():
    evidence = ReportEvidence("synthetic-dataset", "synthetic-run", "completed", 50_000, 3, "csv", None)
    event = {"event": "execution_started", "at": datetime.now(timezone.utc).isoformat()}
    evidence.events = [event] * 100
    evidence.event_count = 500
    pdf = PdfReader(BytesIO(render_pdf("audit-pdf", evidence)))
    assert len(pdf.pages) >= 2
    sections = [page.extract_text() for page in pdf.pages]
    assert "Showing 100 of 500" in sections[0]
    assert sum("Time (UTC)" in page for page in sections) >= 2
    assert all("DataClean AI" in page and f"Page {index}" in page for index, page in enumerate(sections, 1))

    change = {"operation_id": "=1+1", "issues": ["issue-0001"], "column_id": "c2", "kind": "cell",
              "before": "raw private value", "after": "raw private value", "validation_passed": True}
    binary = export_changes_xlsx(evidence, ({**change, "row_id": f"synthetic:csv:r{index + 2}"}
                                           for index in range(50_000)))
    with BytesIO(binary) as stream:
        workbook = load_workbook(stream, read_only=True)
        rows = workbook["Masked changes"].iter_rows()
        next(rows)
        first = next(rows)
        assert first[0].value == "=1+1" and first[0].data_type == "s"
        assert first[5].value == "[masked]" and first[6].value == "[masked]"
        for count, row in enumerate(rows, 2):
            pass
        assert count == 50_000 and row[2].value == 50_001
        workbook.close()
