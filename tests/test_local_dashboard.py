import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from apps import ui_client
from apps.api import create_app
from apps.design import PAGES
from data_cleaning_agent.application import local_access
from data_cleaning_agent.config import PROJECT_ROOT


def test_local_credentials_are_reused_and_api_still_authenticates(tmp_path, monkeypatch):
    monkeypatch.setattr(local_access, "root_path", lambda: tmp_path)
    local_access.prepare_local_session()
    session = local_access.read_local_session()
    local_access.prepare_local_session()
    assert session == local_access.read_local_session()
    assert session.token.get_secret_value() not in repr(session)
    with pytest.raises(ValueError, match="does not match"):
        local_access.prepare_local_session("another")
    with TestClient(create_app(tmp_path)) as api:
        assert api.get("/me").status_code == 401
        response = api.get("/me", headers={"Authorization": f"Bearer {session.token.get_secret_value()}"})
        assert response.json()["workspace"] == "local"
        assert "execute" in response.json()["permissions"]


def test_local_session_rejects_disabled_and_non_loopback_modes(monkeypatch):
    monkeypatch.delenv(local_access.LOCAL_MODE, raising=False)
    with pytest.raises(ui_client.ApiError, match="loopback"):
        ui_client.local_session("127.0.0.1")
    monkeypatch.setenv(local_access.LOCAL_MODE, "1")
    with pytest.raises(ui_client.ApiError, match="loopback"):
        ui_client.local_session("0.0.0.0")


def test_direct_dashboard_and_guided_upload_without_token_widget(tmp_path, monkeypatch):
    monkeypatch.setattr(local_access, "root_path", lambda: tmp_path)
    local_access.prepare_local_session()
    session = local_access.read_local_session()
    monkeypatch.setenv(local_access.LOCAL_MODE, "1")

    def request(method, path, token, **kwargs):
        assert token == session.token.get_secret_value()
        assert method == "GET"
        if path == "/me":
            return {"workspace": "local", "permissions": ["execute"]}
        if path == "/overview":
            return dict(datasets=0, processed_rows=0, latest=None, findings=0, completed_operations=0,
                        pending_approvals=0, resolved=0)
        if path == "/datasets":
            return []
        if path == "/system/providers":
            return {"live_enabled": False, "models": [], "checked_at": None}
        if path == "/system/storage":
            return {"sqlite": "available", "astra_configured": False, "cloud_opt_in_enabled": False}
        raise AssertionError(path)

    monkeypatch.setattr(ui_client, "request", request)
    app = AppTest.from_file(str(PROJECT_ROOT / "apps" / "dashboard.py")).run()
    assert not app.exception and not app.error
    assert app.title[0].value == PAGES[0]
    assert not app.text_input
    assert not any(widget.label in {"Sign in", "Sign out"} for widget in app.button)
    next(widget for widget in app.button if widget.label == "Upload your first dataset").click().run()
    assert app.title[0].value == PAGES[1]
    assert not app.exception
