"""Serve the React build and mediate authenticated loopback requests."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
import httpx
from starlette.background import BackgroundTask
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.staticfiles import StaticFiles

from data_cleaning_agent.application.datasets import UPLOAD_LIMIT
from data_cleaning_agent.application.local_access import LOCAL_MODE, read_local_session
from data_cleaning_agent.config import PROJECT_ROOT

ROUTE = re.compile(r"(?:health|me|overview|system|datasets|runs|rules)(?:/[a-zA-Z0-9_-]+)*")
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def create_frontend(build: Path = PROJECT_ROOT / "frontend" / "dist"):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        base = urlsplit(os.environ.get("CLEANING_API_URL", "http://127.0.0.1:8000"))
        if (base.scheme != "http" or base.hostname not in LOOPBACK or base.path
                or base.username or base.password or base.query or base.fragment):
            raise ValueError("The API must use a loopback HTTP address.")
        async with httpx.AsyncClient(base_url=base.geturl(), trust_env=False, timeout=60) as client:
            app.state.backend = client
            yield

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    def error(status: int, code: str, message: str):
        return JSONResponse({"error": {"code": code, "message": message}}, status,
                            headers={"Cache-Control": "no-store"})

    @app.get("/ui-health")
    async def health():
        if not (build / "index.html").is_file():
            return error(503, "missing_build", "Build the React frontend first.")
        return {"status": "ok"}

    @app.api_route("/api/{path:path}", methods=["GET", "POST"])
    async def proxy(path: str, request: Request):
        origin = request.headers.get("origin")
        host_origin = f"http://{request.headers.get('host')}"
        if (os.environ.get(LOCAL_MODE) != "1" or not request.client or request.client.host not in LOOPBACK
                or request.headers.get("x-dataclean-client") != "workspace"
                or request.headers.get("sec-fetch-site") not in {None, "same-origin"}
                or (origin is not None and origin != host_origin)
                or (request.method == "POST" and origin != host_origin)):
            return error(403, "local_access_required", "Open DataClean AI from its local workspace URL.")
        if not ROUTE.fullmatch(path):
            return error(404, "unknown_route", "This workspace route is unavailable.")
        headers = {}
        content = None
        if request.method == "POST":
            limit = UPLOAD_LIMIT if path == "datasets" else 1024 * 1024
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    return error(413, "payload_too_large", "Use a smaller file or request.")
                body.extend(chunk)
            content = bytes(body)
            headers["Content-Type"] = request.headers.get("content-type", "application/json")
        try:
            headers["Authorization"] = f"Bearer {read_local_session().token.get_secret_value()}"
        except (OSError, ValueError):
            return error(503, "workspace_unavailable", "Start DataClean AI to prepare the local workspace.")
        client = request.app.state.backend
        try:
            upstream = await client.send(client.build_request(
                request.method, "/" + path, params=request.query_params.multi_items(),
                headers=headers, content=content,
            ), stream=True)
        except httpx.RequestError:
            return error(503, "backend_unavailable", "The backend is unavailable. Check the launcher, then retry.")
        forwarded = {name: upstream.headers[name] for name in ("content-type", "content-disposition")
                     if name in upstream.headers}
        return StreamingResponse(upstream.aiter_bytes(), status_code=upstream.status_code,
                                 headers={**forwarded, "Cache-Control": "no-store",
                                          "X-Content-Type-Options": "nosniff"},
                                 background=BackgroundTask(upstream.aclose))

    app.mount("/assets", StaticFiles(directory=build / "assets", check_dir=False), name="assets")

    @app.get("/")
    async def index():
        if not (build / "index.html").is_file():
            return error(503, "missing_build", "Build the React frontend first.")
        return FileResponse(build / "index.html", headers={
            "Cache-Control": "no-cache",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                       "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; "
                                       "form-action 'self'; object-src 'none'; frame-src blob:",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        })

    return app


app = create_frontend()
