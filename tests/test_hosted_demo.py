from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi.testclient import TestClient
import pytest
from openpyxl import Workbook

pytest.importorskip("defusedxml", reason="Install requirements-hosted.txt to test public demo mode")
from apps.hosted import COOKIE, SESSION_SECONDS, create_hosted_app


ORIGIN = "https://demo.example"
MARKER = {"X-DataClean-Client": "workspace", "Origin": ORIGIN}
UPLOAD = {**MARKER, "Content-Type": "application/octet-stream"}


def test_session_authorization_and_cleanup(tmp_path):
    now = [123.0]
    app = create_hosted_app(ORIGIN, "api.example", clock=lambda: now[0], temp_parent=tmp_path)
    with TestClient(app, base_url=ORIGIN, headers=MARKER) as first:
        second = TestClient(app, base_url=ORIGIN, headers=MARKER)
        assert first.get("/health").json()["mode"] == "hosted-demo"
        assert first.get("/api/datasets", headers={"Authorization": "Bearer invented"}).status_code == 401
        assert first.post("/api/session", headers={"Origin": "https://other.example"}).status_code == 403
        assert "access-control-allow-origin" not in first.options("/api/session").headers
        started = first.post("/api/session")
        assert started.status_code == 201
        assert started.json() == {"active": True}
        cookie = started.headers["set-cookie"]
        assert all(value in cookie for value in (COOKIE, "HttpOnly", "Secure", "SameSite=strict", "Path=/"))
        assert "domain=" not in cookie.lower()
        assert started.headers["cache-control"] == "private, no-store"
        assert second.post("/api/session").status_code == 201
        saved = first.post("/api/datasets?name=safe.csv", headers=UPLOAD, content=b"id,region\n1,East\n2,West\n")
        assert saved.status_code == 201, saved.text
        dataset = saved.json()["id"]
        assert second.get("/api/datasets").json() == []
        assert second.get(f"/api/datasets/{dataset}").status_code == 404
        assert second.get(f"/api/datasets/{dataset}/downloads/profile-pdf").status_code == 404
        other = second.post("/api/datasets?name=other.csv", headers=UPLOAD, content=b"id\n1\n").json()["id"]
        slots = app.state.demo_sessions.slots
        assert slots.acquire(blocking=False)
        try:
            for browser, key in ((first, dataset), (second, other)):
                busy = browser.post(f"/api/datasets/{key}/profile", json={})
                assert busy.status_code == 429, busy.text
                assert busy.json()["error"]["code"] == "local_queue_full"
        finally:
            slots.release()
        assert first.post(f"/api/datasets/{dataset}/plans", json={"mode": "live", "confirm_live": True}).status_code == 403
        assert first.get("/api/system/storage").json()["astra_configured"] is False
        session_root = app.state.demo_sessions.root
        assert len(list(session_root.iterdir())) == 2
        now[0] += SESSION_SECONDS + 1
        assert first.get("/api/datasets").status_code == 401
        assert first.get("/api/session").json() == {"active": False}
        first.portal.call(app.state.demo_sessions.collect)
        assert list(session_root.iterdir()) == []
    assert list(tmp_path.iterdir()) == []


def test_hosted_resource_and_upload_guards(tmp_path):
    app = create_hosted_app(ORIGIN, "api.example", temp_parent=tmp_path)
    with TestClient(app, base_url=ORIGIN, headers=MARKER) as client:
        assert client.post("/api/session").status_code == 201
        assert client.post("/api/datasets?name=big.csv", headers=UPLOAD, content=b"x" * 262145).status_code == 413
        limit = client.post("/api/datasets?name=rows.csv", headers=UPLOAD, content=b"id\n" + b"1\n" * 301)
        assert limit.status_code == 422, limit.text
        workbook = Workbook()
        workbook.active.append(["Example"])
        workbook.create_sheet("Other").merge_cells("A1:O2")
        source = BytesIO()
        workbook.save(source)
        rejected = client.post("/api/datasets?name=wide.xlsx", headers=UPLOAD, content=source.getvalue())
        assert rejected.status_code == 413, rejected.text
        archive = BytesIO()
        with ZipFile(archive, "w", ZIP_DEFLATED) as file:
            file.writestr("workbook.xml", b"x" * (4 * 1024 * 1024 + 1))
        assert client.post("/api/datasets?name=expanded.xlsx", headers=UPLOAD, content=archive.getvalue()).status_code == 413
        embedded = BytesIO()
        with ZipFile(embedded, "w", ZIP_DEFLATED) as file:
            file.writestr("xl/media/sample.png", b"synthetic placeholder")
        rejected = client.post("/api/datasets?name=embedded.xlsx", headers=UPLOAD, content=embedded.getvalue())
        assert rejected.status_code == 422
        assert rejected.json()["error"]["code"] == "demo_embedded_workbook_content"
        assert client.get("/api/datasets").json() == []
        for _ in range(2):
            assert TestClient(app, base_url=ORIGIN, headers=MARKER).post("/api/session").status_code == 201
        assert TestClient(app, base_url=ORIGIN, headers=MARKER).post("/api/session").status_code == 429
        for _ in range(175):
            client.get("/api/session")
        assert client.get("/api/session").status_code == 429
