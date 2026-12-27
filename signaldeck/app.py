"""Application factory: configuration, middleware, background work and the static frontend."""
import asyncio
import logging
import os
import sqlite3
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .api import assistant, incidents, logs, playback, sources, system
from .api.deps import Services
from .assistant import Investigator
from .config import DEFAULT_DETECTOR, MAX_BODY, MAX_UPLOAD, PUBLIC_FIRST_SCENARIO_SECONDS, PUBLIC_WRITES_PER_MINUTE, ROOT
from .demo import Demo, Replay
from .ingestion import scan
from .retrieval import LocalModel, Retrieval
from .store import LIVE_DETECTORS, Store

log = logging.getLogger(__name__)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def public_demo() -> bool:
    return os.getenv("SIGNALDECK_PUBLIC_DEMO", "").lower() in {"1", "true", "yes"}


def public_hosts() -> set[str]:
    """Extra host names a public demo answers on, from SIGNALDECK_ALLOWED_HOSTS and Render's own variable."""
    names = os.getenv("SIGNALDECK_ALLOWED_HOSTS", "").split(",") + [os.getenv("RENDER_EXTERNAL_HOSTNAME", "")]
    return {name.strip().lower() for name in names if name.strip()}


class WriteLimiter:
    """Allows each client a fixed number of writes per minute; memory stays bounded by pruning idle clients."""
    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window = limit, window
        self.clients: dict[str, deque[float]] = {}

    def allow(self, client: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        if len(self.clients) > 10_000:
            self.clients = {key: hits for key, hits in self.clients.items() if hits and hits[-1] > now - self.window}
        hits = self.clients.setdefault(client, deque())
        while hits and hits[0] <= now - self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return False
        hits.append(now)
        return True


async def worker(store: Store, demo: Demo, replay: Replay) -> None:
    """Tick the demo, tail live sources and advance replay, forever."""
    def run():
        for operation in (demo.tick, lambda: scan(store), replay.tick):
            try:
                operation()
            except (OSError, sqlite3.Error, ValueError):
                log.exception("Background operation failed")

    while True:
        await asyncio.to_thread(run)
        await asyncio.sleep(0.30)


async def seed_public_demo(demo: Demo, store: Store, delay: float = PUBLIC_FIRST_SCENARIO_SECONDS) -> None:
    """Start demo traffic, then run one database failure once a normal baseline exists."""
    demo.control("start")
    store.mark_changed()
    await asyncio.sleep(delay)
    if demo.active and not demo.scenario:
        demo.control("trigger", "database")
        store.mark_changed()


def build_services(directory: Path | str | None = None) -> Services:
    """Validate configuration from the environment and create the shared services."""
    if zone := os.getenv("SIGNALDECK_SYSLOG_TZ"):
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("SIGNALDECK_SYSLOG_TZ must name an installed IANA timezone") from error
    directory = Path(directory or os.getenv("SIGNALDECK_DATA", ROOT / ".local")).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    detector = os.getenv("SIGNALDECK_LIVE_DETECTOR", DEFAULT_DETECTOR)
    if detector not in LIVE_DETECTORS:
        raise ValueError(f"SIGNALDECK_LIVE_DETECTOR must be one of {', '.join(LIVE_DETECTORS)}")
    store = Store(directory / "signaldeck.sqlite3", live_detector=detector)
    model = LocalModel()
    retrieval = Retrieval(store, model, ROOT / "knowledge")
    return Services(
        directory=directory, store=store, model=model, retrieval=retrieval,
        demo=Demo(store, directory / "demo"), replay=Replay(store),
        investigator=Investigator(store, retrieval, model), public=public_demo(),
    )


def create_app(directory: Path | str | None = None) -> FastAPI:
    services = build_services(directory)

    @asynccontextmanager
    async def lifespan(app):
        tasks = [asyncio.create_task(worker(services.store, services.demo, services.replay))]
        if services.public:
            tasks.append(asyncio.create_task(seed_public_demo(services.demo, services.store)))
        yield
        for task in tasks:
            task.cancel()
        for task in tasks:
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="SignalDeck", lifespan=lifespan)
    extra_hosts = public_hosts() if services.public else set()
    if services.public and not extra_hosts:
        raise ValueError("SIGNALDECK_PUBLIC_DEMO needs SIGNALDECK_ALLOWED_HOSTS, such as signaldeck.example.com")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver", *sorted(extra_hosts)])
    allowed_origins = LOCAL_HOSTS | extra_hosts
    limiter = WriteLimiter(PUBLIC_WRITES_PER_MINUTE)
    app.state.services = services
    app.state.store = services.store
    app.state.retrieval = services.retrieval

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        """Refuse requests from other sites' pages and oversized bodies; in a public demo, also rate-limit writes."""
        origin = request.headers.get("origin")
        if origin:
            try:
                allowed = urlsplit(origin).hostname in allowed_origins
            except ValueError:
                allowed = False
            if not allowed:
                return JSONResponse({"detail": "Only local app origins may access SignalDeck."}, status_code=403)
        if services.public and request.method in {"POST", "PATCH"}:
            # Behind the host's proxy the first X-Forwarded-For address is the visitor.
            forwarded = request.headers.get("x-forwarded-for", "")
            client = forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")
            if not limiter.allow(client):
                return JSONResponse({"detail": "Too many actions in a minute. Wait a moment and try again."}, status_code=429)
        if request.method in {"POST", "PATCH"}:
            length = request.headers.get("content-length")
            maximum = MAX_UPLOAD + 64 * 1024 if request.url.path == "/api/import" else MAX_BODY
            if length and (not length.isdecimal() or int(length) > maximum):
                return JSONResponse({"detail": "Request exceeds the size limit."}, status_code=413)
        return await call_next(request)

    for module in (system, sources, playback, logs, incidents, assistant):
        app.include_router(module.router)

    frontend = ROOT / "frontend" / "dist"
    if (frontend / "index.html").is_file():
        app.mount("/assets", StaticFiles(directory=frontend / "assets"), name="assets")

        @app.get("/signaldeck.svg", include_in_schema=False)
        def favicon():
            return FileResponse(frontend / "signaldeck.svg")

        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(frontend / "index.html", headers={"Cache-Control": "no-cache"})

    return app
