"""Live log sources and historical imports."""
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from ..config import MAX_UPLOAD
from ..ingestion import ingest_history
from ..parsing import redact
from .deps import Services, private_only, services
from .schemas import SourceInput, SourceStatus

router = APIRouter(prefix="/api")


@router.get("/sources")
def sources(app: Services = Depends(services)):
    return app.store.list_sources()


@router.post("/sources", status_code=201, dependencies=[Depends(private_only)])
def add_source(body: SourceInput, app: Services = Depends(services)):
    try:
        path = Path(body.path).expanduser().resolve(strict=True)
    except (OSError, ValueError, RuntimeError):
        raise HTTPException(422, "Enter an existing local file or directory.") from None
    directory = app.directory
    overlaps = path == directory or path.is_relative_to(directory) or directory.is_relative_to(path)
    if overlaps or not (path.is_file() or path.is_dir()):
        raise HTTPException(422, "Choose a regular log file or directory outside SignalDeck's data folder.")
    for registered in app.store.live_source_paths(exclude=path):
        other = Path(registered)
        if path.is_relative_to(other) or other.is_relative_to(path):
            raise HTTPException(409, "An overlapping log source is already registered.")
    return app.store.source(path, "live", redact(body.label.strip() or path.stem))


@router.patch("/sources/{source_id}", dependencies=[Depends(private_only)])
def source_status(source_id: int, body: SourceStatus, app: Services = Depends(services)):
    if not app.store.is_live_source(source_id):
        raise HTTPException(404, "Live source not found.")
    app.store.update_source(source_id, active=int(body.active), state="waiting" if body.active else "paused")
    return {"active": body.active}


@router.post("/import", status_code=201, dependencies=[Depends(private_only)])
def upload(file: UploadFile = File(...), app: Services = Depends(services)):
    content = file.file.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "Choose a log file of 5 MiB or less.")
    if not content.strip() or b"\0" in content:
        raise HTTPException(422, "Choose a nonempty plain text log.")
    return ingest_history(app.store, redact(file.filename or "import.log"), content)
