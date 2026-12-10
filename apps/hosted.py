"""Separate ASGI entry point for the temporary, deterministic hosted demo."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256
import logging
import os
from pathlib import Path
import secrets
import shutil
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from time import monotonic
from typing import Callable
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware

from apps.api import create_app, problem
from apps.hosted_limits import DEMO_LIMITS, DemoApplication, upload_limits
from data_cleaning_agent.application.catalog import AppError
from data_cleaning_agent.storage.governance_models import Authority

COOKIE = "__Host-dataclean-demo"
SESSION_SECONDS = 30 * 60
MAX_SESSIONS = 3
JSON_BYTES = 16 * 1024
LOGGER = logging.getLogger(__name__)


@dataclass
class Session:
    service: DemoApplication
    authority: Authority
    expires: float
    requests: deque
    in_flight: int = 0


def within_limit(samples: deque, now: float, period: int, limit: int) -> bool:
    while samples and samples[0] <= now - period:
        samples.popleft()
    if len(samples) >= limit:
        return False
    samples.append(now)
    return True


class DemoSessions:
    def __init__(self, root: Path, clock: Callable[[], float]):
        self.root = root
        self.clock = clock
        self.items: dict[str, Session] = {}
        self.arrivals = deque()
        self.issuance = deque()
        self.slots = BoundedSemaphore(1)
        self.in_flight = 0
        self.expensive = asyncio.Lock()

    async def collect(self, *, all_sessions: bool = False) -> None:
        now = self.clock()
        for key, session in list(self.items.items()):
            if session.in_flight or not (all_sessions or session.expires <= now):
                continue
            # Keep expired entries counted until jobs finish and disk cleanup succeeds.
            try:
                await run_in_threadpool(self._clean, session)
            except OSError:
                LOGGER.warning("Demo workspace cleanup will be retried.")
            else:
                self.items.pop(key)

    def _clean(self, session: Session) -> None:
        session.service.close()
        root = session.service.catalog.root.resolve()
        if root.parent != self.root:
            raise RuntimeError("Refusing cleanup outside the demo root.")
        shutil.rmtree(root)

    def lookup(self, request: Request) -> Session | None:
        token = request.cookies.get(COOKIE, "")
        if len(token) != 43:
            return None
        session = self.items.get(sha256(token.encode()).hexdigest())
        return session if session and session.expires > self.clock() else None

    def create(self) -> tuple[str, Session]:
        now = self.clock()
        if len(self.items) >= MAX_SESSIONS or not within_limit(self.issuance, now, SESSION_SECONDS, 12):
            raise AppError(429, "demo_sessions_full")
        workspace = uuid4().hex
        service = DemoApplication(self.root / workspace, self.slots)
        authority = service.catalog.identity(service.catalog.provision(workspace, "manager"))
        token = secrets.token_urlsafe(32)
        session = Session(service, authority, now + SESSION_SECONDS, deque())
        self.items[sha256(token.encode()).hexdigest()] = session
        return token, session


class HostedBoundary:
    def __init__(self, app, origin: str):
        self.app = app
        self.origin = origin

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def protected_send(message):
            if message["type"] == "http.response.start":
                response_headers = MutableHeaders(scope=message)
                response_headers["Cache-Control"] = "private, no-store"
                response_headers["X-Content-Type-Options"] = "nosniff"
            await send(message)

        async def deny(status, code):
            await problem(status, code)(scope, receive, protected_send)

        path, method = scope["path"], scope["method"]
        if path == "/health" and method == "GET":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        headers = request.headers
        if (not path.startswith("/api/") or method not in {"GET", "POST"}
                or path in {"/api/docs", "/api/redoc", "/api/openapi.json"}):
            await deny(404, "request_rejected")
            return
        if (headers.get("x-dataclean-client") != "workspace"
                or headers.get("sec-fetch-site") not in {None, "same-origin"}
                or headers.get("origin") not in {None, self.origin}
                or method == "POST" and headers.get("origin") != self.origin):
            await deny(403, "demo_origin_required")
            return

        sessions: DemoSessions = request.app.state.demo_sessions
        if sessions.in_flight >= 8 or not within_limit(sessions.arrivals, sessions.clock(), 60, 360):
            await deny(429, "demo_rate_limit")
            return
        session = sessions.lookup(request)
        if path not in {"/api/session", "/api/upload-limits"} and session is None:
            await deny(401, "demo_session_expired")
            return
        if session and not within_limit(session.requests, sessions.clock(), 60, 180):
            await deny(429, "demo_rate_limit")
            return
        upload = path == "/api/datasets" and method == "POST"
        limit = DEMO_LIMITS.bytes if upload else JSON_BYTES
        if len(scope["query_string"]) > 2048:
            await deny(413, "payload_too_large")
            return
        length = headers.get("content-length")
        if length is not None and (not length.isascii() or not length.isdigit() or len(length) > 8 or int(length) > limit):
            await deny(413, "payload_too_large")
            return
        received = 0
        deadline = monotonic() + (30 if upload else 20)

        async def bounded_receive():
            nonlocal received
            try:
                message = await asyncio.wait_for(receive(), timeout=min(10, deadline - monotonic()))
            except TimeoutError:
                raise HTTPException(status_code=408, detail="request_rejected") from None
            received += len(message.get("body", b""))
            if received > limit:
                raise HTTPException(status_code=413, detail="payload_too_large")
            return message

        if session:
            request.state.demo_service = session.service
            request.state.demo_authority = session.authority
        heavy = (method == "POST" and path != "/api/session") or any(
            part in path for part in ("/preview", "/profile", "/plan", "/downloads/", "/history", "/validation",
                                      "/findings", "/rules", "/audit", "/overview"))
        sessions.in_flight += 1
        if session:
            session.in_flight += 1
        try:
            if heavy:
                try:
                    await asyncio.wait_for(sessions.expensive.acquire(), timeout=8)
                except TimeoutError:
                    await deny(429, "demo_processing_busy")
                    return
                try:
                    if session and session.expires <= sessions.clock():
                        await deny(401, "demo_session_expired")
                    elif upload or "/downloads/" in path or path.endswith("/sheet"):
                        # The foreground lock excludes other job submissions until
                        # this request finishes. A running job retains its slot.
                        if not sessions.slots.acquire(blocking=False):
                            await deny(429, "demo_processing_busy")
                            return
                        try:
                            await self.app(scope, bounded_receive, protected_send)
                        finally:
                            sessions.slots.release()
                    else:
                        await self.app(scope, bounded_receive, protected_send)
                finally:
                    sessions.expensive.release()
            else:
                await self.app(scope, bounded_receive, protected_send)
        finally:
            sessions.in_flight -= 1
            if session:
                session.in_flight -= 1


def create_hosted_app(origin: str, backend_host: str, *, clock: Callable[[], float] = monotonic,
                      temp_parent: Path | None = None) -> FastAPI:
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"})
            or not parsed.hostname or parsed.netloc != parsed.hostname + (f":{parsed.port}" if parsed.port else "")
            or parsed.path or parsed.query or parsed.fragment or not backend_host or "*" in backend_host):
        raise ValueError("Configure one exact HTTPS application origin and a trusted backend host.")

    @asynccontextmanager
    async def lifespan(app):
        with TemporaryDirectory(prefix="dataclean-demo-", dir=temp_parent) as directory:
            sessions = DemoSessions(Path(directory).resolve(), clock)
            app.state.demo_sessions = sessions
            stop = asyncio.Event()

            async def sweep():
                while not stop.is_set():
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=15)
                    except TimeoutError:
                        await sessions.collect()

            sweeper = asyncio.create_task(sweep())
            try:
                yield
            finally:
                stop.set()
                await sweeper
                await sessions.collect(all_sessions=True)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan, redirect_slashes=False)
    app.add_middleware(HostedBoundary, origin=origin)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[backend_host, parsed.hostname])

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "hosted-demo"}

    @app.get("/api/session")
    async def session_status(request: Request):
        return {"active": request.app.state.demo_sessions.lookup(request) is not None}

    @app.get("/api/upload-limits")
    async def limits():
        return upload_limits()

    @app.post("/api/session")
    async def session_start(request: Request):
        sessions: DemoSessions = request.app.state.demo_sessions
        if sessions.lookup(request):
            return {"active": True}
        try:
            token, _ = sessions.create()
        except AppError as exc:
            return problem(exc.status, exc.code)
        response = JSONResponse({"active": True}, status_code=201)
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, secure=True, httponly=True, samesite="strict", path="/")
        return response

    app.mount("/api", create_app(hosted=True))
    return app


def application() -> FastAPI:
    return create_hosted_app(os.environ["DATACLEAN_DEMO_ORIGIN"], os.environ["DATACLEAN_DEMO_HOST"])
