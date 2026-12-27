"""Incident list, detail, status changes, baseline acceptance, similar incidents and reports."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from ..store import Store
from .deps import Services, services
from .schemas import IncidentStatus, Mode

router = APIRouter(prefix="/api")


def require_incident(store: Store, incident_id: int) -> dict:
    incident = store.incident(incident_id)
    if not incident:
        raise HTTPException(404, "Incident not found.")
    return incident


@router.get("/incidents")
def incidents(mode: Mode = "all", q: str = Query("", max_length=100),
              severity: Literal["", "low", "medium", "high", "critical"] = "",
              status: Literal["", "open", "investigating", "resolved"] = "",
              app: Services = Depends(services)):
    return app.store.list_incidents(mode, q, severity, status)


@router.get("/incidents/{incident_id}")
def incident(incident_id: int, app: Services = Depends(services)):
    return require_incident(app.store, incident_id)


@router.patch("/incidents/{incident_id}")
def update_incident(incident_id: int, body: IncidentStatus, app: Services = Depends(services)):
    if not app.store.set_incident_status(incident_id, body.status):
        raise HTTPException(404, "Incident not found.")
    return require_incident(app.store, incident_id)


@router.post("/incidents/{incident_id}/accept-baseline")
def accept_baseline(incident_id: int, app: Services = Depends(services)):
    incident = require_incident(app.store, incident_id)
    if app.store.adaptive is None:
        raise HTTPException(409, "Baseline acceptance requires SIGNALDECK_LIVE_DETECTOR=adaptive.")
    if incident["mode"] != "live" or incident["source"] is None:
        raise HTTPException(409, "Only single-source live incidents can change a baseline.")
    return {"accepted_workloads": app.store.accept_baseline(incident["source"], incident["service"])}


@router.get("/incidents/{incident_id}/similar")
def similar(incident_id: int, app: Services = Depends(services)):
    return app.retrieval.similar(require_incident(app.store, incident_id))


@router.get("/incidents/{incident_id}/report")
def report(incident_id: int, app: Services = Depends(services)):
    data = require_incident(app.store, incident_id)
    return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="incident-{incident_id}.json"'})
