"""Loopback-only client for the Streamlit application."""
import os
from urllib.parse import urlsplit

import httpx

from data_cleaning_agent.application.local_access import LOCAL_MODE, read_local_session


class ApiError(ValueError):
    pass


def local_mode():
    return os.environ.get(LOCAL_MODE) == "1"


def local_session(address):
    if not local_mode() or address not in {"127.0.0.1", "localhost", "::1"}:
        raise ApiError("Automatic local access requires an explicitly enabled, loopback-bound dashboard.")
    try:
        return read_local_session()
    except (OSError, ValueError):
        raise ApiError("The local session is unavailable. Use Start-DataClean.ps1 to prepare both services.") from None


def request(method, path, token, *, file=False, **kwargs):
    base = os.environ.get("CLEANING_API_URL", "http://127.0.0.1:8000").rstrip("/")
    endpoint = urlsplit(base)
    if endpoint.scheme != "http" or endpoint.hostname not in {"127.0.0.1", "localhost"} or (
        endpoint.path or endpoint.query or endpoint.fragment or endpoint.username or endpoint.password
    ):
        raise ApiError("Configure CLEANING_API_URL as a loopback HTTP address.")
    headers = {"Authorization": f"Bearer {token}", **kwargs.pop("headers", {})}
    try:
        with httpx.Client(base_url=base, timeout=60, trust_env=False) as client:
            response = client.request(method, path, headers=headers, **kwargs)
    except httpx.TimeoutException:
        raise ApiError("The backend did not respond in time. Retry after the current job finishes.") from None
    except httpx.HTTPError:
        raise ApiError("Could not reach the localhost backend. Start both services with Start-DataClean.ps1.") from None
    if response.is_error:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = "The API could not complete this request."
        if response.status_code == 401 and local_mode():
            message = "The backend did not recognize this local session. Restart both services with Start-DataClean.ps1."
        raise ApiError(message)
    return response.content if file else response.json()
