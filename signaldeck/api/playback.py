"""Demo traffic controls and historical replay."""
from fastapi import APIRouter, Depends, HTTPException

from .deps import Services, private_only, services
from .schemas import DemoInput, ReplayInput

router = APIRouter(prefix="/api")


@router.post("/demo")
def change_demo(body: DemoInput, app: Services = Depends(services)):
    try:
        result = app.demo.control(body.action, body.scenario)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    app.store.mark_changed()
    return result


@router.post("/replay", dependencies=[Depends(private_only)])
def start_replay(body: ReplayInput, app: Services = Depends(services)):
    try:
        return app.replay.start(body.source_id, body.speed)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
