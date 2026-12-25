import asyncio
import json
import logging
import os
import re
import sqlite3
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .assistant import Investigator
from .demo import Demo, Replay
from .ingestion import ingest_history, scan
from .parsing import redact
from .retrieval import LocalModel, Retrieval
from .store import LIVE_DETECTORS, Store, touch

ROOT = Path(__file__).resolve().parents[1]
Mode = Literal["all", "live", "demo", "historical", "replay"]
log = logging.getLogger(__name__)
MAX_UPLOAD = 5 * 1024 * 1024
# Rollback: SIGNALDECK_LIVE_DETECTOR=rolling (previous detector) or baseline (legacy statistics only).
DEFAULT_DETECTOR = "adaptive"  # Promoted on development evidence: docs/ADAPTIVE_DETECTION.md


class SourceInput(BaseModel):
    path: str = Field(min_length=1, max_length=4096)
    label: str = Field(default="", max_length=100)


class SourceStatus(BaseModel):
    active: bool


class DemoInput(BaseModel):
    action: Literal["start", "stop", "reset", "trigger"]
    scenario: str = Field(default="", max_length=32)


class ReplayInput(BaseModel):
    source_id: int = Field(gt=0)
    speed: int = Field(ge=1, le=100)


class AssistantInput(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    incident_id: int | None = Field(default=None, gt=0)
    mode: Mode = "all"


class IncidentStatus(BaseModel):
    status: Literal["open", "investigating", "resolved"]


async def worker(store, demo, replay):
    def run():
        for operation in (demo.tick, lambda: scan(store), replay.tick):
            try:
                operation()
            except (OSError, sqlite3.Error, ValueError):
                log.exception("Background operation failed")

    while True:
        await asyncio.to_thread(run)
        await asyncio.sleep(0.30)


def create_app(directory=None):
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
    demo, replay = Demo(store, directory / "demo"), Replay(store)
    investigator = Investigator(store, retrieval, model)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(worker(store, demo, replay))
        yield
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    app = FastAPI(title="SignalDeck", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])
    app.state.store = store
    app.state.retrieval = retrieval

    @app.middleware("http")
    async def local_requests(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin:
            try:
                local = urlsplit(origin).hostname in {"127.0.0.1", "localhost", "::1"}
            except ValueError:
                local = False
            if not local:
                return JSONResponse({"detail": "Only local app origins may access SignalDeck."}, status_code=403)
        if request.method in {"POST", "PATCH"}:
            length = request.headers.get("content-length")
            maximum = MAX_UPLOAD + 64 * 1024 if request.url.path == "/api/import" else 32_768
            if length and (not length.isdecimal() or int(length) > maximum):
                return JSONResponse({"detail": "Request exceeds the size limit."}, status_code=413)
        return await call_next(request)

    @app.get("/api/dashboard")
    def overview(mode: Mode = "all", minutes: int = Query(15, ge=15, le=1440)):
        return store.overview(mode, minutes)

    @app.get("/api/status")
    def status():
        return {"demo": demo.snapshot(), "replay": replay.snapshot(), "ollama": model.availability(),
                "live_detector": store.detector,
                "live_sources": store.rows("SELECT count(*) AS count FROM sources WHERE active=1 AND mode='live'")[0]["count"]}

    @app.get("/api/sources")
    def sources():
        rows = store.rows("SELECT * FROM sources ORDER BY id DESC LIMIT 100")
        for row in rows:
            row["signals"] = store.signal_coverage(row["id"])
        return rows

    @app.post("/api/sources", status_code=201)
    def add_source(body: SourceInput):
        try:
            path = Path(body.path).expanduser().resolve(strict=True)
        except (OSError, ValueError, RuntimeError):
            raise HTTPException(422, "Enter an existing local file or directory.") from None
        overlaps = path == directory or path.is_relative_to(directory) or directory.is_relative_to(path)
        if overlaps or not (path.is_file() or path.is_dir()):
            raise HTTPException(422, "Choose a regular log file or directory outside SignalDeck's data folder.")
        for registered in store.rows("SELECT path FROM sources WHERE mode='live' AND path<>?", (str(path),)):
            other = Path(registered["path"])
            if path.is_relative_to(other) or other.is_relative_to(path):
                raise HTTPException(409, "An overlapping log source is already registered.")
        return store.source(path, "live", redact(body.label.strip() or path.stem))

    @app.patch("/api/sources/{source_id}")
    def source_status(source_id: int, body: SourceStatus):
        if not store.rows("SELECT id FROM sources WHERE id=? AND mode='live'", (source_id,)):
            raise HTTPException(404, "Live source not found.")
        store.update_source(source_id, active=int(body.active), state="waiting" if body.active else "paused")
        return {"active": body.active}

    @app.post("/api/import", status_code=201)
    def upload(file: UploadFile = File(...)):
        content = file.file.read(MAX_UPLOAD + 1)
        if len(content) > MAX_UPLOAD:
            raise HTTPException(413, "Choose a log file of 5 MiB or less.")
        if not content.strip() or b"\0" in content:
            raise HTTPException(422, "Choose a nonempty plain text log.")
        return ingest_history(store, redact(file.filename or "import.log"), content)

    @app.post("/api/demo")
    def change_demo(body: DemoInput):
        try:
            result = demo.control(body.action, body.scenario)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        with store.connect(write=True) as db:
            touch(db)
        return result

    @app.post("/api/replay")
    def start_replay(body: ReplayInput):
        try:
            return replay.start(body.source_id, body.speed)
        except ValueError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/api/logs")
    def events(mode: Mode = "all", start: float = Query(0, ge=0), end: float | None = Query(None, gt=0),
               severity: str = Query("", max_length=20), service: str = Query("", max_length=120),
               q: str = Query("", max_length=160), verdict: str = Query("", max_length=30),
               limit: int = Query(100, ge=1, le=200), before: str = Query("", max_length=60)):
        cursor = None
        if before:
            try:
                ts, event_id = before.split(",")
                cursor = float(ts), int(event_id)
            except ValueError:
                raise HTTPException(422, "Invalid log page cursor.") from None
        return store.events(mode, start, end, severity, service, q, verdict, limit, cursor)

    @app.get("/api/incidents")
    def incidents(mode: Mode = "all", q: str = Query("", max_length=100),
                  severity: Literal["", "low", "medium", "high", "critical"] = "",
                  status: Literal["", "open", "investigating", "resolved"] = ""):
        filters = "WHERE (?='all' OR mode=?) AND (?='' OR severity=?) AND (?='' OR status=?)"
        q = q.strip()
        if match := re.fullmatch(r"(?:INC-)?0*(\d{1,12})", q, flags=re.I):
            search = "AND id=?"
            search_values: tuple[int | str, ...] = (int(match[1]),)
        else:
            search = "AND (?='' OR instr(lower(title || ' ' || service),lower(?))>0)"
            search_values = (q, q)
        return store.rows(
            f"SELECT id,title,service,severity,status,started,updated,count,mode FROM incidents {filters} {search} "
            "ORDER BY updated DESC,id DESC LIMIT 120",
            (mode, mode, severity, severity, status, status, *search_values),
        )

    def require_incident(incident_id):
        incident = store.incident(incident_id)
        if not incident:
            raise HTTPException(404, "Incident not found.")
        return incident

    @app.get("/api/incidents/{incident_id}")
    def incident(incident_id: int):
        return require_incident(incident_id)

    @app.patch("/api/incidents/{incident_id}")
    def update_incident(incident_id: int, body: IncidentStatus):
        with store.connect(write=True) as db:
            if not db.execute("UPDATE incidents SET status=? WHERE id=?", (body.status, incident_id)).rowcount:
                raise HTTPException(404, "Incident not found.")
            touch(db)
        return require_incident(incident_id)

    @app.post("/api/incidents/{incident_id}/accept-baseline")
    def accept_baseline(incident_id: int):
        incident = require_incident(incident_id)
        if store.adaptive is None:
            raise HTTPException(409, "Baseline acceptance requires SIGNALDECK_LIVE_DETECTOR=adaptive.")
        if incident["mode"] != "live" or incident["source"] is None:
            raise HTTPException(409, "Only single-source live incidents can change a baseline.")
        return {"accepted_workloads": store.accept_baseline(incident["source"], incident["service"])}

    @app.get("/api/incidents/{incident_id}/similar")
    def similar(incident_id: int):
        return retrieval.similar(require_incident(incident_id))

    @app.get("/api/incidents/{incident_id}/report")
    def report(incident_id: int):
        data = require_incident(incident_id)
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="incident-{incident_id}.json"'})

    @app.post("/api/assistant")
    def ask(body: AssistantInput):
        try:
            return investigator.ask(body.question, body.incident_id, body.mode)
        except sqlite3.OperationalError as error:
            log.warning("Assistant query interrupted: %s", error)
            raise HTTPException(503, "The query exceeded its time limit or the local database is busy.") from error

    @app.get("/api/evaluation")
    def evaluation():
        results = {}
        for name in ("ml", "rag", "system", "live", "investigation", "job-models", "adaptive-detection", "fresh-holdout"):
            path = ROOT / "docs" / f"metrics-{name}.json"
            results[name.replace("-", "_")] = json.loads(path.read_text()) if path.is_file() else None
        return results

    @app.get("/api/updates")
    async def stream(request: Request):
        async def updates():
            version = None
            heartbeat = 0
            while not await request.is_disconnected():
                data = await asyncio.to_thread(store.rows, "SELECT version FROM changes WHERE singleton=1")
                latest = data[0]["version"]
                if latest != version:
                    version = latest
                    yield f"data: {version}\n\n"
                elif heartbeat % 15 == 0:
                    yield ": heartbeat\n\n"
                heartbeat += 1
                await asyncio.sleep(1)
        return StreamingResponse(updates(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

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
