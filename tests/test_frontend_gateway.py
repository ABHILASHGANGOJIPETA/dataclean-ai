"""The browser transport must enforce the local trust boundary."""
from types import SimpleNamespace

import httpx
from fastapi.testclient import TestClient
from pydantic import SecretStr

from apps import frontend


def test_gateway_origin_and_private_authorization(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<title>DataClean AI</title>", encoding="utf-8")
    monkeypatch.setenv(frontend.LOCAL_MODE, "1")
    monkeypatch.setenv("CLEANING_API_URL", "http://127.0.0.1:8000")
    monkeypatch.setattr(frontend, "read_local_session",
                        lambda: SimpleNamespace(token=SecretStr("synthetic-server-token")))
    forwarded = []

    async def upstream(request, *, stream):
        forwarded.append(request)
        return httpx.Response(202, json={"state": "planning"}, request=request)

    with TestClient(frontend.create_frontend(tmp_path), base_url="http://127.0.0.1:8501",
                    client=("127.0.0.1", 50000)) as browser:
        monkeypatch.setattr(browser.app.state.backend, "send", upstream)
        assert browser.get("/").headers["content-security-policy"].startswith("default-src 'self'")
        assert browser.get("/api/datasets").status_code == 403
        marker = {"X-DataClean-Client": "workspace"}
        assert browser.get("/api/datasets", headers={**marker, "Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert browser.post("/api/datasets", headers=marker, json={}).status_code == 403
        assert browser.post("/api/datasets", headers={**marker, "Origin": "http://localhost:8501"},
                            json={}).status_code == 403
        assert browser.get("/api/datasets/%2e%2e/%2e%2e/docs", headers=marker).status_code == 404
        assert forwarded == []
        response = browser.post("/api/datasets/example/plans?dataset_id=example", json={"mode": "manual"},
                                headers={**marker, "Origin": "http://127.0.0.1:8501",
                                         "Authorization": "Bearer untrusted-browser-value"})
        assert response.status_code == 202
        assert response.headers["Cache-Control"] == "no-store"
        assert response.json() == {"state": "planning"}
        assert forwarded[0].headers["Authorization"] == "Bearer synthetic-server-token"
        assert "origin" not in forwarded[0].headers
        assert forwarded[0].url.host == "127.0.0.1"
        assert forwarded[0].url.params["dataset_id"] == "example"
