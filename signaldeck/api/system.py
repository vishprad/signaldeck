"""Dashboard, runtime status, evaluation results and the live update stream."""
import asyncio
import json

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from ..config import EVALUATION_METRICS, ROOT
from .deps import Services, services
from .schemas import Mode

router = APIRouter(prefix="/api")


@router.get("/dashboard")
def overview(mode: Mode = "all", minutes: int = Query(15, ge=15, le=1440), app: Services = Depends(services)):
    return app.store.overview(mode, minutes)


@router.get("/status")
def status(app: Services = Depends(services)):
    return {"demo": app.demo.snapshot(), "replay": app.replay.snapshot(), "ollama": app.model.availability(),
            "live_detector": app.store.detector, "live_sources": app.store.live_source_count(), "public_demo": app.public}


@router.get("/evaluation")
def evaluation():
    results = {}
    for name in EVALUATION_METRICS:
        path = ROOT / "docs" / f"metrics-{name}.json"
        results[name.replace("-", "_")] = json.loads(path.read_text()) if path.is_file() else None
    return results


@router.get("/updates")
async def stream(request: Request, app: Services = Depends(services)):
    async def updates():
        version = None
        heartbeat = 0
        while not await request.is_disconnected():
            latest = await asyncio.to_thread(app.store.change_version)
            if latest != version:
                version = latest
                yield f"data: {version}\n\n"
            elif heartbeat % 15 == 0:
                yield ": heartbeat\n\n"
            heartbeat += 1
            await asyncio.sleep(1)
    return StreamingResponse(updates(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
